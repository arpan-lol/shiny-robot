"""Checkpoint and run the model-selected job retrieval graph."""

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing, nullcontext
from datetime import datetime, timezone
from math import ceil
from typing import Literal
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, ValidationError

from backend import public_errors
from backend.config import (
    MAX_CLARIFICATION_QUESTIONS, MAX_EXPLORED_TARGET_MULTIPLIER, MAX_SEARCH_BROADENINGS, MIN_CLARIFICATION_QUESTIONS,
)
from backend.services.analysis_service import AnalysisError, Extraction, analyse_postings, review_postings
from backend.services.employer_feeds import country_code
from backend.services.job_source import JobPage, JobSource
from backend.services.model_service import azure_response_headers
from backend.services.model_budget import prepare_model_call, run_model_budget
from backend.services.run_control import continue_retrieval
from backend.services.parallel_search import SearchProvider, fetch_parallel, has_search_capacity
from backend.services.posting_merge import PostingMerge
from backend.services.prompts.search import SEARCH_INSTRUCTIONS
from backend.services.trace_service import TraceStore, trace_event
from backend.types.retrieval import (
    AnalyseRetrieval,
    AnswerQuestions,
    ClarificationAnswer,
    ClarificationField,
    Cohort,
    Outcome,
    RetrievalRequest,
    RetrievalState,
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
    broader_queries: list[str]
    naukri_experience: Literal["0-1", "1-3", "3-5", "5-10", "10+"] | None = None
    internship_only: bool = False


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


def _build_graph(model: BaseChatModel | None, providers: list[SearchProvider], default_sources: frozenset[str]):
    def selected_providers(state: RetrievalState) -> list[SearchProvider]:
        selected = state.get("request", {}).get("sources")
        names = default_sources if selected is None else selected
        return [provider for provider in providers if provider.name in names]

    def can_review_more(plan: SearchPlan, explored: int, reviewed: int) -> bool:
        return reviewed < plan.target_postings and explored < plan.target_postings * MAX_EXPLORED_TARGET_MULTIPLIER

    async def fetch_to_target(
        state: RetrievalState, plan: SearchPlan, cohorts: list[Cohort], keywords: str,
    ) -> RetrievalState:
        providers = selected_providers(state)
        writer = get_stream_writer()
        writer({"activity": {"phase": "searching", "message": f"Searching for {keywords}."}})
        progress = {
            name: {"unavailable": True}
            for name, item in state.get("provider_progress", {}).items() if item.get("unavailable")
        }
        merge = PostingMerge(state.get("jobs", {}), state.get("analysed_job_ids", []))
        cohorts = [cohort.copy() for cohort in cohorts]
        by_label = {cohort["label"]: cohort for cohort in cohorts}
        errors = list(state.get("source_errors", []))
        successful = any(cohort.get("searched") for cohort in cohorts)
        evidence = [Extraction.model_validate(item) for item in state.get("extracted_evidence", [])]
        reviewed = {job_id for item in evidence for job_id in item.reviewed_posting_ids}
        excluded = {job_id for item in evidence for job_id in item.excluded_postings}
        attempted = set(state.get("analysed_job_ids", []))
        review_stopped = False

        def accept_page(provider: SearchProvider, cohort: Cohort, page: JobPage) -> None:
            nonlocal successful
            market = cohort["label"]
            if page.invalid_rows and not page.jobs:
                errors.append(f"{provider.name} · {market}: no usable job records.")
                return
            successful = True
            by_label[market]["searched"] = True
            if page.invalid_rows:
                errors.append(f"{provider.name} · {market}: some records could not be read.")

            # Each completed page updates the same deduper without yielding between rows.
            updates = {}
            for job in page.jobs:
                row = job.model_dump(mode="json", by_alias=True, exclude_none=True)
                if (update := merge.add(row, market, provider.name)) and update["id"] not in excluded:
                    updates[update["id"]] = update
            for payload in updates.values():
                writer(payload)

        while can_review_more(plan, len(merge.jobs), len(reviewed)) and has_search_capacity(providers, cohorts, progress):
            if not await continue_retrieval():
                break
            before = len(merge.jobs)
            results = await fetch_parallel(providers, keywords, cohorts, progress, accept_page)
            for provider, result in zip(providers, results, strict=True):
                if result.progress.get("attempts"):
                    progress[provider.name] = result.progress
                errors.extend(result.errors)
            await trace_event("search.pass", {
                "keywords": keywords, "targetPostings": plan.target_postings,
                "uniqueBefore": before, "uniqueAfter": len(merge.jobs), "progress": progress,
            })
            if not await continue_retrieval():
                break
            if len(merge.jobs) == before or model is None:
                continue
            try:
                evidence = await review_postings(model, {
                    **state, "jobs": merge.jobs, "cohorts": cohorts,
                    "search_keywords": plan.keywords, "search_plan": plan.model_dump(mode="json"),
                    "analysed_job_ids": list(attempted),
                    "extracted_evidence": [item.model_dump(mode="json") for item in evidence],
                }, on_event=lambda name, payload: writer({name: payload}), screen=True)
            except AnalysisError as error:
                await trace_event("analysis.review_stopped", error)
                review_stopped = True
                break
            attempted.update(merge.jobs)
            merge.mark_analysed(attempted)
            reviewed = {job_id for item in evidence for job_id in item.reviewed_posting_ids}
            excluded = {job_id for item in evidence for job_id in item.excluded_postings}
            budget = run_model_budget.get()
            await trace_event("search.reviewed", {
                "exploredPostingCount": len(merge.jobs), "reviewedPostingCount": len(reviewed),
                "excludedPostingCount": len(excluded), "targetPostings": plan.target_postings,
                "estimatedModelUsd": budget.estimated_usd if budget is not None else None,
            })
            if (budget is not None and budget.exhausted) or (not reviewed and len(excluded) < len(attempted)):
                review_stopped = True
                break

        finishing_early = not await continue_retrieval()
        if finishing_early:
            review_stopped = True
            pending = merge.jobs.keys() - attempted
            if pending:
                evidence.append(Extraction(
                    skills=[], pay=[], batch_has_postings=False, failed_posting_ids=sorted(pending),
                ))
            attempted.update(pending)
        count = len(merge.jobs)
        if finishing_early and not reviewed:
            status = "empty"
        elif count:
            status = "retrieved"
        else:
            status = "empty" if successful else "failed"
        await trace_event("search.completed", {
            "uniquePostings": count, "reviewedPostingCount": len(reviewed), "targetPostings": plan.target_postings,
            "reviewStopped": review_stopped,
        })
        previous_attempts = state.get("source_attempts", {})
        attempts = {
            name: previous_attempts.get(name, 0) + progress.get(name, {}).get("attempts", 0)
            for name in previous_attempts.keys() | progress.keys()
        }
        return {
            "provider_calls": sum(attempts.values()),
            "provider_progress": progress,
            "source_attempts": attempts,
            "source_errors": list(dict.fromkeys(errors)),
            "tried_queries": [*state.get("tried_queries", []), keywords],
            "retrieval_stop": None,
            "search_keywords": plan.keywords,
            "search_plan": plan.model_dump(mode="json"),
            "cohorts": cohorts,
            "jobs": merge.jobs,
            "analysed_job_ids": list(attempted),
            "extracted_evidence": [item.model_dump(mode="json") for item in evidence],
            "review_stopped": review_stopped,
            **({"model_token_rate_limit": state["model_token_rate_limit"]} if "model_token_rate_limit" in state else {}),
            "questions": [],
            "outcome": _outcome(status),
        }

    async def search(state: RetrievalState) -> RetrievalState:
        if not await continue_retrieval():
            return {"questions": [], "outcome": _outcome("empty", message="No postings had been reviewed.")}
        providers = selected_providers(state)
        if not providers:
            return {"questions": [], "outcome": _outcome("unavailable", message=public_errors.SERVICE_UNAVAILABLE)}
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
            keywords: str, start_date: str, end_date: str,
            broader_queries: list[str],
            country: str | None = None, location: str | None = None,
            naukri_experience: str | None = None, internship_only: bool = False,
        ) -> RetrievalState:
            """Retrieve job listings using the selected role keywords and requested market."""
            plan = SearchPlan(
                keywords=keywords, startDate=start_date, endDate=end_date, targetPostings=request.target_postings,
            )
            if plan.end_date > today:
                raise ValueError("The planned end date cannot be in the future.")
            variants = {}
            original = " ".join(plan.keywords.casefold().split())
            for query in broader_queries:
                query = " ".join(query.split())
                if query and query.casefold() != original:
                    variants.setdefault(query.casefold(), query)
            queries = list(variants.values())[:MAX_SEARCH_BROADENINGS]
            await trace_event("search.plan", {**plan.model_dump(mode="json"), "broaderQueries": queries})
            if request.places:
                cohorts = _selected_cohorts(request.places)
            else:
                terms = SearchTerms(keywords=keywords, country=country_code(country), location=location)
                if request.country is not None and terms.country != request.country:
                    raise ValueError("Search country must match the selected country.")
                if not any(provider.source.supports_country(terms.country) for provider in providers):
                    raise ValueError("The configured source does not support this search country.")
                cohorts = [_cohort(terms.country, request.location or terms.location)]
            for cohort in cohorts:
                if naukri_experience is not None:
                    cohort["naukri_experience"] = naukri_experience
                if internship_only:
                    cohort["internship_only"] = True
            token_limit = (azure_response_headers.get() or {}).get("x-ratelimit-limit-tokens", "")
            fetch_state = state
            if token_limit.isdecimal() and int(token_limit) > 0:
                fetch_state = {**state, "model_token_rate_limit": int(token_limit)}
            result = await fetch_to_target(fetch_state, plan, cohorts, plan.keywords)
            return {**result, "broader_queries": queries}

        choices = {search_jobs.name: search_jobs, request_clarification.name: request_clarification}
        intake = request.model_dump(exclude={"sources", "target_postings"}, exclude_none=True, exclude_defaults=True)
        if request.places:
            intake["places"] = [place.model_dump(exclude={"id"}, exclude_none=True) for place in request.places]
        today = datetime.now(timezone.utc).date()
        payload = {
            "intake": intake,
            "clarifications": state.get("history", []),
            "today": today.isoformat(),
        }
        await trace_event("search.input", payload)
        azure_response_headers.set({})
        try:
            messages = [("system", SEARCH_INSTRUCTIONS), ("human", json.dumps(payload, ensure_ascii=False))]
            bound, record = prepare_model_call(model, list(choices.values()), messages)
            decision = None
            try:
                decision = await bound.ainvoke(messages)
            finally:
                record(decision)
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

    def after_fetch(state: RetrievalState) -> Literal["Broaden", "__end__"]:
        next_query = len(state.get("tried_queries", [])) - 1
        if not 0 <= next_query < len(state.get("broader_queries", [])):
            return END
        plan = SearchPlan.model_validate(state["search_plan"])
        reviewed = {job_id for item in state.get("extracted_evidence", []) for job_id in item["reviewed_posting_ids"]}
        if state.get("review_stopped") or not can_review_more(plan, len(state["jobs"]), len(reviewed)):
            return END
        # Reset query-specific cursors, but preserve source-wide rejections.
        progress = {
            name: {"unavailable": True}
            for name, item in state["provider_progress"].items() if item.get("unavailable")
        }
        return "Broaden" if has_search_capacity(selected_providers(state), state["cohorts"], progress) else END

    async def broaden(state: RetrievalState) -> RetrievalState:
        query = state["broader_queries"][len(state["tried_queries"]) - 1]
        await trace_event("search.broadened", {"keywords": query, "previousQueries": state["tried_queries"]})
        plan = SearchPlan.model_validate(state["search_plan"])
        reviewed = {job_id for item in state.get("extracted_evidence", []) for job_id in item["reviewed_posting_ids"]}
        cohorts = state["cohorts"]
        indian_markets = sum(cohort["country"] == "in" for cohort in cohorts)
        if indian_markets:
            per_market = ceil((plan.target_postings - len(reviewed)) / indian_markets)
            cohorts = [{**cohort, "naukri_result_goal": per_market} if cohort["country"] == "in" else cohort for cohort in cohorts]
        return await fetch_to_target(state, plan, cohorts, query)

    def after_search(state: RetrievalState) -> Literal["Ask", "Broaden", "__end__"]:
        return "Ask" if state.get("questions") else after_fetch(state)

    async def analyse(state: RetrievalState) -> RetrievalState:
        if state.get("analysis") is not None:
            await trace_event("analysis.reused", {"postingCount": len(state["jobs"])})
            return {"analysis_error": None}
        if model is None:
            return {"analysis_error": public_errors.ANALYSIS_FAILED}
        try:
            writer = get_stream_writer()
            writer({"activity": {"phase": "analysing", "message": "Reading the retrieved postings."}})
            brief, evidence = await analyse_postings(
                model, state,
                on_summarizing=lambda: writer({
                    "activity": {"phase": "summarizing", "message": "Writing the market brief."},
                }),
                on_event=lambda name, payload: writer({name: payload}),
            )
        except AnalysisError as error:
            await trace_event("analysis.error", error)
            return {"analysis_error": public_errors.ANALYSIS_FAILED}
        result = brief.model_dump(mode="json", by_alias=True, exclude_none=True)
        await trace_event("analysis.result", result)
        incomplete = {job_id for item in evidence for job_id in item["failed_posting_ids"]}
        return {
            "analysis": result,
            "analysis_error": None,
            "analysed_job_ids": [job_id for job_id in state["jobs"] if job_id not in incomplete],
            "extracted_evidence": evidence,
        }

    def next_action(state: RetrievalState) -> Literal["Search", "Analyse"]:
        return "Analyse" if state.get("action") == "analyse" else "Search"

    return (
        StateGraph(RetrievalState)
        .add_node("Search", search)
        .add_node("Broaden", broaden)
        .add_node("Ask", ask)
        .add_node("Analyse", analyse)
        .add_conditional_edges(START, next_action)
        .add_conditional_edges("Search", after_search)
        .add_conditional_edges("Broaden", after_fetch)
        .add_edge("Ask", "Search")
        .add_edge("Analyse", END)
        .compile(checkpointer=InMemorySaver())
    )


class RetrievalService:
    def __init__(self, model: BaseChatModel | None, source: JobSource | None, trace_store: TraceStore | None = None, *,
                 additional_sources: list[SearchProvider] | None = None, default_sources: frozenset[str] | None = None):
        providers = ([SearchProvider("SerpApi", source)] if source else [])
        self._providers = [*providers, *(additional_sources or [])]
        self._default_sources = (self.source_ids() & default_sources) if default_sources is not None else self.source_ids()
        # A deployment with only optional sources can still search.
        if not self._default_sources:
            self._default_sources = self.source_ids()
        self._graph = _build_graph(model, self._providers, frozenset(self._default_sources))
        self._trace_store = trace_store
        self._running: set[str] = set()

    def source_ids(self) -> set[str]:
        return {provider.name for provider in self._providers}

    def default_source_ids(self) -> set[str]:
        return self._default_sources.copy()

    async def stream(
        self, request: RetrievalRequest, raw_request: dict | None = None, *,
        new_thread_id: str | None = None,
    ) -> AsyncGenerator[tuple[str, dict], None]:
        thread_id = (
            new_thread_id or str(uuid4())
            if isinstance(request, StartRetrieval)
            else str(request.thread_id)
        )
        trace = self._trace_store.run(thread_id, request, raw_request=raw_request) if self._trace_store else nullcontext()
        async with trace:
            async with aclosing(self._stream(request, thread_id)) as events:
                async for name, payload in events:
                    await trace_event("sse.event", {"event": name, "data": payload})
                    yield name, payload

    async def _stream(
        self, request: RetrievalRequest, thread_id: str,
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
                elif isinstance(request, AnalyseRetrieval) and (
                    state.get("jobs") or state.get("outcome", {}).get("status") == "empty"
                ) and not snapshot.interrupts:
                    graph_input = {"action": "analyse"}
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
                        elif "job_excluded" in chunk["data"]:
                            yield "job_excluded", chunk["data"]["job_excluded"]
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
                if brief := values.get("analysis"):
                    yield "analysis", brief
                    yield "end", _outcome("analysed")
                else:
                    yield "end", _outcome(
                        "analysis_failed",
                        message=values.get("analysis_error") or "The analysis stopped before completing.",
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
                yield "end", outcome
        finally:
            self._running.difference_update(locked_threads)
