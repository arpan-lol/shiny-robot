"""POST endpoint for retrieving and analysing job postings."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from backend.controllers.retrieval_controller import retrieval_controller
from backend.services.retrieval_service import RetrievalService
from backend.services.sse_service import server_sent_events
from backend.types.retrieval import RetrievalRequest

router = APIRouter(prefix="/api/runs")


@router.post("/stream", response_class=EventSourceResponse)
async def stream_retrieval(
    request: RetrievalRequest,
    http_request: Request,
    controller: Annotated[RetrievalService, Depends(retrieval_controller)],
) -> AsyncIterator[ServerSentEvent]:
    async with aclosing(server_sent_events(controller.stream(request, await http_request.json()))) as events:
        async for event in events:
            yield event
