"""POST endpoint for retrieving and analysing job postings."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import timedelta
import logging
import os
from typing import Annotated, Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from backend import public_errors
from backend.config import DEFAULT_TARGET_POSTINGS, PREFERENCE_RETENTION_DAYS
from backend.controllers.retrieval_controller import SOURCE_LABELS, retrieval_controller
from backend.services.analysis_service import has_experience_distribution, public_analysis
from backend.services.preference_store import PreferenceStore, RunPreferences
from backend.services.retrieval_service import RetrievalService
from backend.services.run_service import RunConflict, RunNotFound, RunService, RunStore, display_run_title
from backend.services.sse_service import server_sent_events
from backend.types.retrieval import ClarificationAnswer, RetrievalRequest, StartRetrieval

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/runs")
_runs: RunService | None = None
Retrieval = Annotated[RetrievalService, Depends(retrieval_controller)]
PREFERENCES_COOKIE = "scout_preferences"


async def run_service(retrieval: Retrieval) -> RunService:
    global _runs
    if _runs is None:
        database_url = os.getenv("DATABASE_URL", "").strip()
        if not database_url:
            raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE)
        _runs = RunService(RunStore(database_url), retrieval)
    try:
        await _runs.prepare()
    except psycopg.Error:
        raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE) from None
    return _runs


Runs = Annotated[RunService, Depends(run_service)]


class StopRun(BaseModel):
    action: Literal["pause", "finish"]


class StartRun(StartRetrieval):
    remember_preferences: bool = Field(default=False, alias="rememberPreferences")


def preferences_for(request: Request) -> tuple[PreferenceStore | None, UUID | None]:
    store = getattr(request.app.state, "preference_store", None)
    try:
        browser = UUID(request.cookies.get(PREFERENCES_COOKIE, ""))
    except ValueError:
        browser = None
    if browser is not None and browser.version != 4:
        browser = None
    return store, browser


@router.post("", status_code=202)
async def start_run(body: StartRun, request: Request, response: Response, runs: Runs):
    available = runs.retrieval.source_ids()
    intake = StartRetrieval.model_validate(body.model_dump(exclude_unset=True, exclude={"remember_preferences"}, by_alias=True))
    store, browser = preferences_for(request)
    try:
        if store is not None and browser is not None and (saved := await store.get(browser)) is not None:
            intake = saved.apply(intake, available)
    except psycopg.Error as error:
        if body.remember_preferences:
            raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE) from None
        logger.warning("Could not load saved preferences (%s)", type(error).__name__)
    if intake.sources is not None and (not intake.sources or set(intake.sources) - available):
        raise HTTPException(422, "Select at least one available job source.")
    if body.remember_preferences:
        if store is None:
            raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE)
        browser = browser or uuid4()
        try:
            await store.save(browser, RunPreferences.from_intake(intake))
        except psycopg.Error:
            raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE) from None
        local_http = request.url.scheme == "http" and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
        response.set_cookie(
            PREFERENCES_COOKIE, str(browser), path="/api/runs", httponly=True, secure=not local_http,
            samesite="strict", max_age=int(timedelta(days=PREFERENCE_RETENTION_DAYS).total_seconds()),
        )
    return {"id": await runs.start(intake)}


@router.get("")
async def list_runs(runs: Runs):
    return [{**run, "title": display_run_title(run["title"])} for run in await runs.list_runs()]


@router.get("/sources")
async def list_sources(retrieval: Retrieval, request: Request, response: Response):
    available = retrieval.source_ids()
    enabled = retrieval.default_source_ids()
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    result = {"defaultTargetPostings": DEFAULT_TARGET_POSTINGS, "sources": [
        {"id": source, "label": label, "available": source in available, "enabled": source in enabled}
        for source, label in SOURCE_LABELS.items()
    ]}
    store, browser = preferences_for(request)
    if store is not None and browser is not None:
        try:
            if (preferences := await store.get(browser)) is not None:
                result["preferences"] = preferences.model_dump(mode="json", by_alias=True)
        except psycopg.Error as error:
            logger.warning("Could not load saved preferences (%s)", type(error).__name__)
    return result


@router.delete("/preferences", status_code=204)
async def forget_preferences(request: Request, response: Response):
    store, browser = preferences_for(request)
    if browser is not None:
        if store is None:
            raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE)
        try:
            await store.forget(browser)
        except psycopg.Error:
            raise HTTPException(503, public_errors.SERVICE_UNAVAILABLE) from None
    response.delete_cookie(PREFERENCES_COOKIE, path="/api/runs", httponly=True, samesite="strict")


async def find_run(run_id: UUID, runs: Runs) -> dict:
    try:
        return await runs.get(run_id)
    except RunNotFound:
        raise HTTPException(404, public_errors.RUN_NOT_FOUND) from None


@router.get("/{run_id}")
async def get_run(run_id: UUID, runs: Runs):
    row = await find_run(run_id, runs)
    public = {key: value for key, value in row.items() if key != "intake"}
    return {**public, "title": display_run_title(row["title"])}


@router.post("/{run_id}/answer", status_code=202)
async def answer_run(run_id: UUID, body: ClarificationAnswer, runs: Runs):
    await find_run(run_id, runs)
    try:
        await runs.answer(run_id, body)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except RunConflict:
        raise HTTPException(409, public_errors.ACTION_CONFLICT) from None
    return {"id": run_id}


@router.post("/{run_id}/stop", status_code=202)
async def stop_run(run_id: UUID, body: StopRun, runs: Runs):
    await find_run(run_id, runs)
    try:
        await runs.stop(run_id, finish=body.action == "finish")
    except RunConflict as error:
        raise HTTPException(409, str(error)) from None
    return {"id": run_id}


@router.post("/{run_id}/resume", status_code=202)
async def resume_run(run_id: UUID, runs: Runs):
    await find_run(run_id, runs)
    try:
        await runs.resume(run_id)
    except RunConflict as error:
        raise HTTPException(409, str(error)) from None
    return {"id": run_id}


@router.get("/{run_id}/events", response_class=EventSourceResponse)
async def run_events(
    run_id: UUID, runs: Runs,
    known_run: Annotated[dict, Depends(find_run)],
    last_event_id: Annotated[int, Header()] = 0,
    after: int = 0,
) -> AsyncIterator[ServerSentEvent]:
    try:
        async with aclosing(runs.events(run_id, max(last_event_id, after))) as source:
            async for event in source:
                if event is None:
                    yield ServerSentEvent(event="caught_up", data={})
                    continue
                payload = event.payload
                if event.event == "market":
                    payload = {**payload, "title": display_run_title(payload["title"])}
                elif event.event == "analysis":
                    role, _, _ = display_run_title(known_run["title"]).partition(" in ")
                    saved_jobs = None
                    if not has_experience_distribution(payload):
                        saved_jobs = await runs.jobs_through(run_id, event.id)
                    payload = public_analysis(payload, role=role, saved_jobs=saved_jobs)
                    if currency := known_run["intake"].get("currency"):
                        payload["requestedCurrency"] = currency
                yield ServerSentEvent(id=str(event.id), event=event.event, data=payload)
    except Exception as error:
        logger.error("Run event stream failed (%s)", type(error).__name__)
        yield ServerSentEvent(event="end", data={"status": "unavailable", "hasMore": False, "message": public_errors.SERVICE_UNAVAILABLE})
    yield ServerSentEvent(event="stream_end", data={})


@router.post("/stream", response_class=EventSourceResponse)
async def stream_retrieval(
    request: RetrievalRequest,
    http_request: Request,
    controller: Annotated[RetrievalService, Depends(retrieval_controller)],
) -> AsyncIterator[ServerSentEvent]:
    try:
        async with aclosing(server_sent_events(controller.stream(request, await http_request.json()))) as events:
            async for event in events:
                yield event
    except Exception as error:
        logger.error("Retrieval stream failed (%s)", type(error).__name__)
        yield ServerSentEvent(event="end", data={"status": "unavailable", "hasMore": False, "message": public_errors.SERVICE_UNAVAILABLE})
