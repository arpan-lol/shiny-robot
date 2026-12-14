"""Checkpoint and run the model-selected job retrieval graph."""

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing, nullcontext
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import DEFAULT_RECURSION_LIMIT
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, ValidationError

from backend import public_errors
from backend.config import (
    MAX_CLARIFICATION_QUESTIONS, MAX_SEARCH_BROADENINGS, MIN_CLARIFICATION_QUESTIONS,
    SERPAPI_CALL_BUDGET,
)
from backend.services.analysis_service import AnalysisError, analyse_postings
from backend.services.employer_feeds import country_code
from backend.services.job_source import JobSource
from backend.services.parallel_search import SearchProvider, fetch_parallel, has_search_capacity, round_robin_rows
from backend.services.posting_merge import PostingMerge
from backend.services.prompts.search import SEARCH_INSTRUCTIONS
from backend.services.trace_service import TraceStore, trace_event
from backend.types.retrieval import (
    AnalyseRetrieval,
    AnswerQuestions,
    ClarificationAnswer,
    ClarificationField,
    Cohort,
    LoadMore,
    Outcome,
    RerunRetrieval,
    RetrievalRequest,
    RetrievalState,
    SearchKeywords,
    SearchPlan,
    SearchPlace,
    SearchTerms,
    StartRetrieval,
    Status,
)

class ClarificationFieldArguments(BaseModel):
    id: str
    label: str
    type: Literal["text", "select"]
    options: list[str]


class ClarificationArguments(BaseModel):
    fields: list[ClarificationFieldArguments]


def clarification_value(response: ClarificationAnswer, fields: list[ClarificationField]) -> str | dict[str, str]:
    if not fields and response.answer:
        return response.answer
    answers = response.answers
    if not fields or answers is None or set(answers) != {field.id for field in fields}:
        raise ValueError("Complete the requested clarification fields.")
    if any(field.type == "select" and answers[field.id] not in field.options for field in fields):
        raise ValueError("Select a listed clarification option.")
    return answers


class SearchToolKeywords(BaseModel):
    keywords: str
    start_date: str
    end_date: str
    target_postings: int


class SearchToolTerms(SearchToolKeywords):
    country: str = Field(description="Two-letter lowercase country code. For India use in, for United States use us.")
    location: str | None


@tool(args_schema=ClarificationArguments)
def request_clarification(fields: list[ClarificationFieldArguments]) -> list[dict]:
    """Build one to three form fields for missing or ambiguous hiring information."""
    validated = [ClarificationField.model_validate(field.model_dump()) for field in fields]
    if not MIN_CLARIFICATION_QUESTIONS <= len(validated) <= MAX_CLARIFICATION_QUESTIONS:
        raise ValueError("Supply one to three clarification fields.")
    if len({field.id for field in validated}) != len(validated):
        raise ValueError("Field IDs must be unique.")
    for field in validated:
        if (field.type == "select") != bool(field.options) or len(set(field.options)) != len(field.options):
            raise ValueError("Only select fields take distinct options.")
    return [field.model_dump() for field in validated]


def _outcome(status: Status, has_more: bool = False, message: str | None = None) -> Outcome:
    result: Outcome = {"status": status, "hasMore": has_more}
    if message:
        result["message"] = message
    return result


def _refinement(state: RetrievalState) -> tuple[str | None, str] | None:
    if not state.get("auto_refine") or not (brief := state.get("analysis")):
        return None
    keywords = " ".join((brief.get("broaderKeywords") or "").split())
    tried = {" ".join(term.casefold().split()) for term in state.get("tried_keywords", [])}
    if state.get("can_broaden") and keywords and keywords.casefold() not in tried:
        return keywords, f"Broadening the search to {keywords}."
    if state.get("outcome", {}).get("hasMore") and (reason := brief.get("moreEvidenceReason")):
        return None, reason
    return None


def _cohort(
    country: str,
    location: str | None,
    kind: Literal["city", "state", "unstructured"] = "unstructured",
) -> Cohort:
    area = f"{location} (state)" if kind == "state" else location
    return {
        "label": f"{area}, {country.upper()}" if area else country.upper(),
        "country": country,
        "location": location,
        "searched": False,
        "kind": kind,
        "cursor": None,
        "has_more": True,
    }


def _selected_cohorts(places: list[SearchPlace]) -> list[Cohort]:
    cohorts = []
    seen_ids = set()
    seen_locations = set()
    for place in places:
        location = place.name
        if place.kind == "city" and place.region and place.region.casefold() != place.name.casefold():
            location = f"{place.name}, {place.region}"
        identity = (place.country, place.kind, str(place.id))
        query = (place.country, place.kind, location.casefold())
        if identity in seen_ids or query in seen_locations:
            continue
        seen_ids.add(identity)
        seen_locations.add(query)
        cohorts.append(_cohort(place.country, location, place.kind))
    return cohorts


def _build_graph(model: BaseChatModel | None, providers: list[SearchProvider]):
    def selected_providers(state: RetrievalState) -> list[SearchProvider]:
        selected = state.get("request", {}).get("sources")
        return providers if selected is None else [provider for provider in providers if provider.name in selected]

    async def fetch_pages(state: RetrievalState, keywords: str, cohorts: list[Cohort]) -> RetrievalState:
        providers = selected_providers(state)
        writer = get_stream_writer()
        requested = state.get("requested_keywords")
        broaden = requested is not None
        tried_keywords = [*state.get("tried_keywords", [])]
        if keywords not in tried_keywords:
            tried_keywords.append(keywords)
        writer({"activity": {"phase": "searching", "message": f"Searching for {keywords}."}})
        progress = state.get("provider_progress", {})
        results = await fetch_parallel(providers, keywords, cohorts, progress, broaden=broaden)
        merge = PostingMerge(state.get("jobs", {}), state.get("analysed_job_ids", []))
        active_cohorts = [cohort.copy() for cohort in cohorts]
        by_label = {cohort["label"]: cohort for cohort in active_cohorts}
        errors = []
        updates = {}
        successful_pages = 0
        for provider, result in zip(providers, results, strict=True):
            progress = {**progress, provider.name: result.progress}
            errors.extend(result.errors)
            for cohort, page in result.pages:
                if page.invalid_rows and not page.jobs:
                    errors.append(f"{provider.name} · {cohort['label']}: no usable job records.")
                    continue
                successful_pages += 1
                by_label[cohort["label"]]["searched"] = True
                if page.invalid_rows:
                    errors.append(f"{provider.name} · {cohort['label']}: some records could not be read.")
        for provider, market, job in round_robin_rows(providers, results, cohorts, merge.jobs):
            row = job.model_dump(mode="json", by_alias=True, exclude_none=True)
            if update := merge.add(row, market, provider):
                updates[update["id"]] = update
        for payload in updates.values():
            writer(payload)

        posting_count = len(merge.jobs)
        has_more = has_search_capacity(providers, active_cohorts, progress)
        can_broaden = len(tried_keywords) <= MAX_SEARCH_BROADENINGS and has_search_capacity(
            providers, active_cohorts, progress, broaden=True,
        )
        stop = None
        if not has_more and not can_broaden:
            stop = "There are no further eligible pages or search requests."
        if state.get("auto_refine") and not successful_pages:
            status = "failed"
        elif posting_count:
            status = "retrieved"
        elif successful_pages:
            status = "empty"
        else:
            status = "failed"
        message = " ".join(errors) if errors else None
        await trace_event("search.pass", {
            "keywords": keywords,
            "broadened": broaden,
            "uniqueBefore": len(state.get("jobs", {})),
            "uniqueAfter": posting_count,
            "hasMore": has_more,
            "canBroaden": can_broaden,
            "progress": progress,
            "stop": stop,
        })
        return {
            "provider_calls": sum(item.get("attempts", 0) for item in progress.values()),
            "provider_progress": progress,
            "can_broaden": can_broaden,
            "tried_keywords": tried_keywords,
            "requested_keywords": None,
            "retrieval_stop": stop,
            "search_keywords": keywords,
            "cohorts": active_cohorts,
            "jobs": merge.jobs,
            "questions": [],
            "outcome": _outcome(status, has_more, message),
            "analysis": None,
        }

    async def search(state: RetrievalState) -> RetrievalState:
        providers = selected_providers(state)
        if not providers:
            return {"questions": [], "outcome": _outcome("unavailable", message=public_errors.SERVICE_UNAVAILABLE)}
        if "search_keywords" in state:
            return await fetch_pages(state, state.get("requested_keywords") or state["search_keywords"], state["cohorts"])
        if model is None:
            return {"questions": [], "outcome": _outcome("unavailable", message=public_errors.SERVICE_UNAVAILABLE)}

        request = StartRetrieval.model_validate(state["request"])
        unsupported = sorted({place.country.upper() for place in request.places if not any(provider.source.supports_country(place.country) for provider in providers)})
        if unsupported:
            codes = ", ".join(unsupported)
            return {
                "questions": [],
                "outcome": _outcome("failed", message=f"The job source does not cover these selected countries: {codes}."),
            }

        schema = SearchToolKeywords if request.places else SearchToolTerms

        @tool(args_schema=schema)
        async def search_jobs(
            keywords: str, start_date: str, end_date: str, target_postings: int,
            country: str | None = None, location: str | None = None,
        ) -> RetrievalState:
            """Retrieve job listings using the selected role keywords and requested market."""
            plan = SearchPlan(keywords=keywords, startDate=start_date, endDate=end_date, targetPostings=target_postings)
            if plan.end_date > today:
                raise ValueError("The planned end date cannot be in the future.")
            saved_plan = plan.model_dump(mode="json")
            await trace_event("search.plan", saved_plan)
            if request.places:
                validated = SearchKeywords(keywords=keywords)
                result = await fetch_pages(state, validated.keywords, _selected_cohorts(request.places))
                return {**result, "search_plan": saved_plan}
            terms = SearchTerms(keywords=keywords, country=country_code(country), location=location)
            if request.country is not None and terms.country != request.country:
                raise ValueError("Search country must match the selected country.")
            if not any(provider.source.supports_country(terms.country) for provider in providers):
                raise ValueError("The configured source does not support this search country.")
            area = _cohort(terms.country, request.location or terms.location)
            result = await fetch_pages(state, terms.keywords, [area])
            return {**result, "search_plan": saved_plan}

        choices = {search_jobs.name: search_jobs, request_clarification.name: request_clarification}
        intake = request.model_dump(exclude_none=True, exclude_defaults=True)
        intake.pop("sources", None)
        if request.places:
            intake["places"] = [place.model_dump(exclude={"id"}, exclude_none=True) for place in request.places]
        today = datetime.now(timezone.utc).date()
        payload = {
            "intake": intake,
            "clarifications": state.get("history", []),
            "today": today.isoformat(),
        }
        await trace_event("search.input", payload)
        try:
            decision = await model.bind_tools(
                list(choices.values()), tool_choice="required", strict=True, parallel_tool_calls=False,
            ).ainvoke(
                [("system", SEARCH_INSTRUCTIONS), ("human", json.dumps(payload, ensure_ascii=False))]
            )
        except Exception as error:
            await trace_event("search.error", error)
            if getattr(error, "status_code", None) in {401, 403, 404}:
                return {"questions": [], "outcome": _outcome("unavailable", message=public_errors.SERVICE_UNAVAILABLE)}
            return {"questions": [], "outcome": _outcome("failed", message=public_errors.SEARCH_FAILED)}

        try:
            await trace_event("agent.decision", decision)
            (call,) = decision.tool_calls
            await trace_event("tool.call", call)
            action = choices[call["name"]]
            result = await action.ainvoke(call["args"])
            await trace_event("tool.result", result)
        except (AttributeError, KeyError, OverflowError, ValidationError, ValueError) as error:
            await trace_event("tool.error", error)
            return {"questions": [], "outcome": _outcome("failed", message=public_errors.SEARCH_FAILED)}

        if action is request_clarification:
            if result:
                return {"questions": [field["label"] for field in result], "clarification_fields": result}
            return {"questions": [], "outcome": _outcome("failed", message=public_errors.SEARCH_FAILED)}
        return result

    def ask(state: RetrievalState) -> RetrievalState:
        questions = state["questions"]
        fields = state.get("clarification_fields", [])
        answer = interrupt({"questions": questions, **({"fields": fields} if fields else {})})
        record = {"questions": questions, "answer": answer}
        if isinstance(answer, dict):
            record = {
                "questions": questions,
                "answer": "\n".join(f"{field['label']} {answer[field['id']]}" for field in fields),
                "answers": answer,
            }
        return {
            "history": [*state.get("history", []), record],
            "questions": [],
            "clarification_fields": [],
        }

    def after_search(state: RetrievalState) -> Literal["Ask", "__end__"]:
        return "Ask" if state.get("questions") else END

    async def analyse(state: RetrievalState) -> RetrievalState:
        if state.get("analysis") is not None:
            await trace_event("analysis.reused", {"postingCount": len(state["jobs"])})
            return {"analysis_error": None}
        if model is None:
            return {"analysis_error": public_errors.ANALYSIS_FAILED}
        try:
            writer = get_stream_writer()
            if state.get("auto_refine"):
                writer({"activity": {"phase": "analysing", "message": "Reading the retrieved postings."}})
            brief, evidence = await analyse_postings(
                model, state,
                on_summarizing=lambda: writer({
                    "activity": {"phase": "summarizing", "message": "Writing the market brief."},
                }),
                on_skill_event=lambda name, payload: writer({name: payload}),
            )
        except AnalysisError as error:
            await trace_event("analysis.error", error)
            return {"analysis_error": public_errors.ANALYSIS_FAILED}
        result = brief.model_dump(mode="json", by_alias=True, exclude_none=True)
        if state.get("auto_refine") and (stop := state.get("retrieval_stop")):
            result["marketPerspective"] = " ".join(filter(None, [result.get("marketPerspective"), stop]))
        await trace_event("analysis.result", result)
        incomplete = {job_id for item in evidence for job_id in item["failed_posting_ids"]}
        return {
            "analysis": result,
            "analysis_error": None,
            "analysed_job_ids": [job_id for job_id in state["jobs"] if job_id not in incomplete],
            "extracted_evidence": evidence,
        }

    def after_analysis(state: RetrievalState) -> Literal["Refine", "__end__"]:
        return "Refine" if _refinement(state) else END

    async def refine(state: RetrievalState) -> RetrievalState:
        decision = _refinement(state)
        if decision is None:
            return {}
        keywords, reason = decision
        get_stream_writer()({"activity": {"phase": "searching", "message": reason}})
        if keywords:
            await trace_event("search.broadened", {"keywords": keywords})
        result = await fetch_pages(
            {**state, "requested_keywords": keywords}, keywords or state["search_keywords"], state["cohorts"],
        )
        if result["outcome"]["status"] not in {"retrieved", "empty"}:
            stop = "The follow-up search did not return a usable page. The brief uses the previously reviewed postings."
            brief = {**state["analysis"]}
            if notes := brief.get("runNotes"):
                brief["runNotes"] = {**notes, "assumptions": [*notes["assumptions"], stop]}
            brief["marketPerspective"] = " ".join(filter(None, [brief.get("marketPerspective"), stop]))
            return {
                **result, "analysis": brief, "can_broaden": False, "retrieval_stop": stop,
                "outcome": _outcome("failed", message=stop),
            }
        return result

    def after_refinement(state: RetrievalState) -> Literal["Analyse", "__end__"]:
        return END if state.get("analysis") is not None else "Analyse"

    def next_action(state: RetrievalState) -> Literal["Search", "Analyse"]:
        return "Analyse" if state.get("action") == "analyse" else "Search"

    return (
        StateGraph(RetrievalState)
        .add_node("Search", search)
        .add_node("Ask", ask)
        .add_node("Analyse", analyse)
        .add_node("Refine", refine)
        .add_conditional_edges(START, next_action)
        .add_conditional_edges("Search", after_search)
        .add_edge("Ask", "Search")
        .add_conditional_edges("Analyse", after_analysis)
        .add_conditional_edges("Refine", after_refinement)
        .compile(checkpointer=InMemorySaver())
    )


class RetrievalService:
    def __init__(self, model: BaseChatModel | None, source: JobSource | None, trace_store: TraceStore | None = None, *,
                 additional_sources: list[SearchProvider] | None = None):
        providers = ([SearchProvider("SerpApi", source, SERPAPI_CALL_BUDGET)] if source else [])
        self._providers = [*providers, *(additional_sources or [])]
        self._graph = _build_graph(model, self._providers)
        self._trace_store = trace_store
        self._running: set[str] = set()

    def source_ids(self) -> set[str]:
        return {provider.name for provider in self._providers}

    async def stream(
        self, request: RetrievalRequest, raw_request: dict | None = None, *,
        new_thread_id: str | None = None, auto_refine: bool = False,
    ) -> AsyncGenerator[tuple[str, dict], None]:
        thread_id = (
            new_thread_id or str(uuid4())
            if isinstance(request, StartRetrieval)
            else str(request.thread_id)
        )
        trace = self._trace_store.run(thread_id, request, raw_request=raw_request) if self._trace_store else nullcontext()
        async with trace:
            async with aclosing(self._stream(request, thread_id, auto_refine=auto_refine)) as events:
                async for name, payload in events:
                    await trace_event("sse.event", {"event": name, "data": payload})
                    yield name, payload

    async def _stream(
        self, request: RetrievalRequest, thread_id: str, *, auto_refine: bool = False,
    ) -> AsyncGenerator[tuple[str, dict], None]:
        config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
        locked_threads = {thread_id}
        if self._running & locked_threads:
            yield "end", _outcome("failed", message="This search is already in progress.")
            return

        self._running.update(locked_threads)
        try:
            if isinstance(request, StartRetrieval):
                graph_input = {
                    "action": "search",
                    "request": request.model_dump(mode="json", by_alias=True, exclude_none=True),
                }
            else:
                previous_config: RunnableConfig = {"configurable": {"thread_id": str(request.thread_id)}}
                snapshot = await self._graph.aget_state(previous_config)
                state: RetrievalState = snapshot.values
                if isinstance(request, AnswerQuestions) and snapshot.interrupts:
                    fields = [ClarificationField.model_validate(field) for field in state.get("clarification_fields", [])]
                    try:
                        answer = clarification_value(request, fields)
                    except ValueError:
                        yield "end", _outcome("failed", message="Complete the requested clarification fields.")
                        return
                    graph_input = Command(resume=answer)
                elif isinstance(request, LoadMore) and state.get("outcome", {}).get("hasMore"):
                    graph_input = {"action": "search", "auto_refine": False}
                elif isinstance(request, AnalyseRetrieval) and (
                    state.get("jobs") or state.get("outcome", {}).get("status") == "empty"
                ) and not snapshot.interrupts:
                    graph_input = {"action": "analyse", "auto_refine": auto_refine}
                    if auto_refine:
                        # Each follow-up consumes a configured provider request or a
                        # one-shot feed query. Allow both graph nodes per pass.
                        passes = sum(
                            provider.request_budget if provider.request_budget is not None else MAX_SEARCH_BROADENINGS + 1
                            for provider in self._providers
                        )
                        config["recursion_limit"] = max(DEFAULT_RECURSION_LIMIT, 2 * passes + 1)
                elif isinstance(request, RerunRetrieval) and state.get("can_broaden"):
                    suggestion = (state.get("analysis") or {}).get("broaderKeywords", "")
                    tried = {" ".join(term.casefold().split()) for term in state.get("tried_keywords", [])}
                    if not suggestion.strip() or " ".join(suggestion.casefold().split()) in tried:
                        yield "end", _outcome("failed", message="No new broader query is available.")
                        return
                    await trace_event("search.broadened", {"keywords": suggestion})
                    graph_input = {"action": "search", "requested_keywords": suggestion, "auto_refine": False}
                else:
                    yield "end", _outcome("failed", message="This action is unavailable for the current search.")
                    return

            yield "run", {"threadId": thread_id}
            questions = None
            values: RetrievalState = {}
            graph_stream = self._graph.astream(graph_input, config, stream_mode=["custom", "values"], version="v2")
            async with aclosing(graph_stream):
                async for chunk in graph_stream:
                    if chunk["type"] == "custom":
                        if activity := chunk["data"].get("activity"):
                            yield "activity", activity
                        elif "skill" in chunk["data"]:
                            yield "skill", chunk["data"]["skill"]
                        elif "skills" in chunk["data"]:
                            yield "skills", chunk["data"]["skills"]
                        else:
                            yield "job", chunk["data"]
                    else:
                        interruptions = chunk.get("interrupts", ())
                        if interruptions:
                            questions = interruptions[0].value
                        values = chunk["data"]

            if questions:
                yield "questions", questions
            elif isinstance(request, AnalyseRetrieval):
                outcome = values.get("outcome", {})
                has_more = outcome.get("hasMore", False)
                if brief := values.get("analysis"):
                    yield "analysis", brief
                    stop = outcome.get("message") if outcome.get("status") == "failed" else None
                    yield "end", {**_outcome("analysed", has_more, stop), "canBroaden": values.get("can_broaden", False)}
                else:
                    yield "end", _outcome(
                        "analysis_failed",
                        has_more,
                        values.get("analysis_error") or "The analysis stopped before completing.",
                    )
            else:
                if values.get("search_keywords"):
                    yield "market", {
                        "keywords": values["search_keywords"],
                        "locations": [
                            cohort["location"] or cohort["country"].upper()
                            for cohort in values.get("cohorts", [])
                        ],
                    }
                outcome = values.get("outcome") or _outcome("failed", message=public_errors.SEARCH_FAILED)
                yield "end", {**outcome, "canBroaden": values.get("can_broaden", False)}
        finally:
            self._running.difference_update(locked_threads)
