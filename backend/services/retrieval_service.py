"""Checkpoint and run the model-selected job retrieval graph."""

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing, nullcontext
from typing import Literal
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ValidationError

from backend.config import (
    MAX_CLARIFICATION_QUESTIONS, MAX_SEARCH_BROADENINGS, MIN_CLARIFICATION_QUESTIONS,
    POSTING_TARGET, SERPAPI_CALL_BUDGET,
)
from backend.services.analysis_service import AnalysisError, analyse_postings
from backend.services.job_source import JobSource
from backend.services.parallel_search import SearchProvider, fetch_parallel, has_search_capacity, round_robin_rows
from backend.services.posting_merge import PostingMerge
from backend.services.prompts.search import SEARCH_INSTRUCTIONS
from backend.services.trace_service import TraceStore, trace_event
from backend.types.retrieval import (
    AnalyseRetrieval,
    AnswerQuestions,
    Cohort,
    LoadMore,
    Outcome,
    RerunRetrieval,
    RetrievalRequest,
    RetrievalState,
    SearchKeywords,
    SearchPlace,
    SearchTerms,
    StartRetrieval,
    Status,
)

class ClarificationArguments(BaseModel):
    questions: list[str]


class SearchToolKeywords(BaseModel):
    keywords: str


class SearchToolTerms(SearchToolKeywords):
    country: str
    location: str | None


@tool(args_schema=ClarificationArguments)
def request_clarification(questions: list[str]) -> list[str]:
    """Ask one to three targeted questions to resolve the role or hiring market."""
    questions = [question.strip() for question in questions]
    if not MIN_CLARIFICATION_QUESTIONS <= len(questions) <= MAX_CLARIFICATION_QUESTIONS or not all(questions):
        raise ValueError("Supply one to three clarification questions.")
    return questions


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


def _build_graph(model: BaseChatModel | None, providers: list[SearchProvider]):
    async def fetch_pages(state: RetrievalState, keywords: str, cohorts: list[Cohort]) -> RetrievalState:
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
            if update := merge.add(row, market, provider, allow_new=len(merge.jobs) < POSTING_TARGET):
                updates[update["id"]] = update
        for payload in updates.values():
            writer(payload)

        posting_count = len(merge.jobs)
        has_more = has_search_capacity(providers, active_cohorts, progress, posting_count)
        can_broaden = len(tried_keywords) <= MAX_SEARCH_BROADENINGS and has_search_capacity(
            providers, active_cohorts, progress, posting_count, broaden=True,
        )
        stop = None
        if posting_count >= POSTING_TARGET:
            stop = f"Reached the target of {POSTING_TARGET} distinct postings."
        elif not has_more and not can_broaden:
            stop = "There are no further eligible pages or search requests."
        if posting_count:
            status = "retrieved"
        elif successful_pages:
            status = "empty"
        else:
            status = "failed"
        message = " ".join(errors) if errors else None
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
        if not providers:
            return {"questions": [], "outcome": _outcome("unavailable", message="No job sources are configured.")}
        if "search_keywords" in state:
            return await fetch_pages(state, state.get("requested_keywords") or state["search_keywords"], state["cohorts"])
        if model is None:
            return {"questions": [], "outcome": _outcome("unavailable", message="The Azure search model has not been configured.")}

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
        async def search_jobs(keywords: str, country: str | None = None, location: str | None = None) -> RetrievalState:
            """Retrieve job listings using the selected role keywords and requested market."""
            if request.places:
                validated = SearchKeywords(keywords=keywords)
                return await fetch_pages(state, validated.keywords, _selected_cohorts(request.places))
            terms = SearchTerms(keywords=keywords, country=country, location=location)
            if request.country is not None and terms.country != request.country:
                raise ValueError("Search country must match the selected country.")
            if not any(provider.source.supports_country(terms.country) for provider in providers):
                raise ValueError("The configured source does not support this search country.")
            area = _cohort(terms.country, request.location or terms.location)
            return await fetch_pages(state, terms.keywords, [area])

        choices = {search_jobs.name: search_jobs, request_clarification.name: request_clarification}
        intake = request.model_dump(exclude_none=True, exclude_defaults=True)
        if request.places:
            intake["places"] = [place.model_dump(exclude={"id"}, exclude_none=True) for place in request.places]
        payload = {
            "intake": intake,
            "clarifications": state.get("history", []),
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
                return {"questions": [], "outcome": _outcome("unavailable", message="Azure rejected the configured search model or credentials.")}
            return {"questions": [], "outcome": _outcome("failed", message="The planning request to Azure failed.")}

        try:
            await trace_event("agent.decision", decision)
            (call,) = decision.tool_calls
            await trace_event("tool.call", call)
            action = choices[call["name"]]
            result = await action.ainvoke(call["args"])
            await trace_event("tool.result", result)
        except (AttributeError, KeyError, OverflowError, ValidationError, ValueError) as error:
            await trace_event("tool.error", error)
            return {"questions": [], "outcome": _outcome("failed", message="The model did not return a usable search decision.")}

        if action is request_clarification:
            if result:
                return {"questions": result}
            return {"questions": [], "outcome": _outcome("failed", message="The model did not return a clarification question.")}
        return result

    def ask(state: RetrievalState) -> RetrievalState:
        questions = state["questions"]
        answer = interrupt({"questions": questions})
        return {
            "history": [*state.get("history", []), {"questions": questions, "answer": answer}],
            "questions": [],
        }

    def after_search(state: RetrievalState) -> Literal["Ask", "__end__"]:
        return "Ask" if state.get("questions") else END

    async def analyse(state: RetrievalState) -> RetrievalState:
        if state.get("analysis") is not None:
            await trace_event("analysis.reused", {"postingCount": len(state["jobs"])})
            return {"analysis_error": None}
        if model is None:
            return {"analysis_error": "The Azure analysis model has not been configured."}
        try:
            writer = get_stream_writer()
            brief, evidence = await analyse_postings(model, state, on_summarizing=lambda: writer({
                "activity": {"phase": "summarizing", "message": "Writing the market brief."},
            }))
        except AnalysisError as error:
            return {"analysis_error": str(error)}
        result = brief.model_dump(mode="json", by_alias=True, exclude_none=True)
        await trace_event("analysis.result", result)
        return {
            "analysis": result,
            "analysis_error": None,
            "analysed_job_ids": list(state["jobs"]),
            "extracted_evidence": evidence,
        }

    def next_action(state: RetrievalState) -> Literal["Search", "Analyse"]:
        return "Analyse" if state.get("action") == "analyse" else "Search"

    return (
        StateGraph(RetrievalState)
        .add_node("Search", search)
        .add_node("Ask", ask)
        .add_node("Analyse", analyse)
        .add_conditional_edges(START, next_action)
        .add_conditional_edges("Search", after_search)
        .add_edge("Ask", "Search")
        .add_edge("Analyse", END)
        .compile(checkpointer=InMemorySaver())
    )


class RetrievalService:
    def __init__(self, model: BaseChatModel | None, source: JobSource | None, trace_store: TraceStore | None = None, *,
                 additional_sources: list[SearchProvider] | None = None):
        providers = ([SearchProvider("SerpApi", source, SERPAPI_CALL_BUDGET)] if source else [])
        self._graph = _build_graph(model, [*providers, *(additional_sources or [])])
        self._trace_store = trace_store
        self._running: set[str] = set()

    async def stream(
        self, request: RetrievalRequest, raw_request: dict | None = None, *, new_thread_id: str | None = None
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

    async def _stream(self, request: RetrievalRequest, thread_id: str) -> AsyncGenerator[tuple[str, dict], None]:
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
                    graph_input = Command(resume=request.answer)
                elif isinstance(request, LoadMore) and state.get("outcome", {}).get("hasMore"):
                    graph_input = {"action": "search"}
                elif isinstance(request, AnalyseRetrieval) and (
                    state.get("jobs") or state.get("outcome", {}).get("status") == "empty"
                ) and not snapshot.interrupts:
                    graph_input = {"action": "analyse"}
                elif isinstance(request, RerunRetrieval) and state.get("can_broaden"):
                    suggestion = (state.get("analysis") or {}).get("broaderKeywords", "")
                    tried = {" ".join(term.casefold().split()) for term in state.get("tried_keywords", [])}
                    if not suggestion.strip() or " ".join(suggestion.casefold().split()) in tried:
                        yield "end", _outcome("failed", message="No new broader query is available.")
                        return
                    await trace_event("search.broadened", {"keywords": suggestion})
                    graph_input = {"action": "search", "requested_keywords": suggestion}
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
                has_more = values.get("outcome", {}).get("hasMore", False)
                if brief := values.get("analysis"):
                    yield "analysis", brief
                    yield "end", {**_outcome("analysed", has_more), "canBroaden": values.get("can_broaden", False)}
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
                outcome = values.get("outcome") or _outcome("failed", message="The search stopped before completing.")
                yield "end", {**outcome, "canBroaden": values.get("can_broaden", False)}
        finally:
            self._running.difference_update(locked_threads)
