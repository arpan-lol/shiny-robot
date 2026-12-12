"""POST endpoint for retrieving and analysing job postings."""

from collections.abc import AsyncIterator
from contextlib import aclosing
import os
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from backend.controllers.retrieval_controller import retrieval_controller
from backend.services.retrieval_service import RetrievalService
from backend.services.run_service import RunConflict, RunNotFound, RunService, RunStore
from backend.services.sse_service import server_sent_events
from backend.types.retrieval import NonBlank, RetrievalRequest, StartRetrieval

router = APIRouter(prefix="/api/runs")
_runs: RunService | None = None
Retrieval = Annotated[RetrievalService, Depends(retrieval_controller)]


class Answer(BaseModel):
    answer: NonBlank


async def run_service(retrieval: Retrieval) -> RunService:
    global _runs
    if _runs is None:
        database_url = os.getenv("DATABASE_URL", "").strip()
        if not database_url:
            raise HTTPException(503, "Postgres is required to save runs.")
        _runs = RunService(RunStore(database_url), retrieval)
    try:
        await _runs.prepare()
    except psycopg.Error:
        raise HTTPException(503, "The run database is unavailable.") from None
    return _runs


Runs = Annotated[RunService, Depends(run_service)]


@router.post("", status_code=202)
async def start_run(request: StartRetrieval, runs: Runs):
    return {"id": await runs.start(request)}


@router.get("")
async def list_runs(runs: Runs):
    return await runs.list_runs()


async def find_run(run_id: UUID, runs: RunService) -> dict:
    try:
        return await runs.get(run_id)
    except RunNotFound:
        raise HTTPException(404, "Run not found.") from None


@router.get("/{run_id}")
async def get_run(run_id: UUID, runs: Runs):
    row = await find_run(run_id, runs)
    return {key: value for key, value in row.items() if key != "intake"}


@router.post("/{run_id}/answer", status_code=202)
async def answer_run(run_id: UUID, body: Answer, runs: Runs):
    await find_run(run_id, runs)
    try:
        await runs.answer(run_id, body.answer)
    except RunConflict as error:
        raise HTTPException(409, str(error)) from None
    return {"id": run_id}


@router.post("/{run_id}/more", status_code=202)
async def get_more(run_id: UUID, runs: Runs):
    await find_run(run_id, runs)
    try:
        await runs.more(run_id)
    except RunConflict as error:
        raise HTTPException(409, str(error)) from None
    return {"id": run_id}


@router.post("/{run_id}/broaden", status_code=202)
async def broaden_run(run_id: UUID, runs: Runs):
    await find_run(run_id, runs)
    try:
        return {"id": await runs.broaden(run_id)}
    except RunConflict as error:
        raise HTTPException(409, str(error)) from None


@router.get("/{run_id}/events", response_class=EventSourceResponse)
async def run_events(
    run_id: UUID, runs: Runs,
    known_run: Annotated[dict, Depends(get_run)],
    last_event_id: Annotated[int, Header()] = 0,
    after: int = 0,
) -> AsyncIterator[ServerSentEvent]:
    async with aclosing(runs.events(run_id, max(last_event_id, after))) as source:
        async for event in source:
            yield ServerSentEvent(id=str(event.id), event=event.event, data=event.payload)
    yield ServerSentEvent(event="stream_end", data={})


@router.post("/stream", response_class=EventSourceResponse)
async def stream_retrieval(
    request: RetrievalRequest,
    http_request: Request,
    controller: Annotated[RetrievalService, Depends(retrieval_controller)],
) -> AsyncIterator[ServerSentEvent]:
    async with aclosing(server_sent_events(controller.stream(request, await http_request.json()))) as events:
        async for event in events:
            yield event
