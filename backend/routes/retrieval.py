"""POST endpoint for retrieving and analysing job postings."""

from collections.abc import AsyncIterator
from contextlib import aclosing
import logging
import os
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from backend import public_errors
from backend.config import DEFAULT_TARGET_POSTINGS
from backend.controllers.retrieval_controller import SOURCE_LABELS, retrieval_controller
from backend.services.analysis_service import has_experience_distribution, public_analysis
from backend.services.retrieval_service import RetrievalService
from backend.services.run_service import RunConflict, RunNotFound, RunService, RunStore, display_run_title
from backend.services.sse_service import server_sent_events
from backend.types.retrieval import ClarificationAnswer, RetrievalRequest, StartRetrieval

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/runs")
_runs: RunService | None = None
Retrieval = Annotated[RetrievalService, Depends(retrieval_controller)]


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


@router.post("", status_code=202)
async def start_run(request: StartRetrieval, runs: Runs):
    if request.sources is not None and (not request.sources or set(request.sources) - runs.retrieval.source_ids()):
        raise HTTPException(422, "Select at least one available job source.")
    return {"id": await runs.start(request)}


@router.get("")
async def list_runs(runs: Runs):
    return [{**run, "title": display_run_title(run["title"])} for run in await runs.list_runs()]


@router.get("/sources")
async def list_sources(retrieval: Retrieval):
    available = retrieval.source_ids()
    enabled = retrieval.default_source_ids()
    return {"defaultTargetPostings": DEFAULT_TARGET_POSTINGS, "sources": [
        {"id": source, "label": label, "available": source in available, "enabled": source in enabled}
        for source, label in SOURCE_LABELS.items()
    ]}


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
