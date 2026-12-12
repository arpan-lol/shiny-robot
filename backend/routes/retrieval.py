"""POST endpoint for starting, resuming, and paging through a retrieval run."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.sse import EventSourceResponse, ServerSentEvent

from backend.controllers.retrieval_controller import retrieval_controller
from backend.services.retrieval_service import RetrievalService
from backend.services.sse_service import server_sent_events
from backend.types.retrieval import AnswerQuestions, LoadMore, StartRetrieval

router = APIRouter(prefix="/api/runs")


@router.post("/stream", response_class=EventSourceResponse)
async def stream_retrieval(
    request: StartRetrieval | AnswerQuestions | LoadMore,
    controller: Annotated[RetrievalService, Depends(retrieval_controller)],
) -> AsyncIterator[ServerSentEvent]:
    async with aclosing(server_sent_events(controller.stream(request))) as events:
        async for event in events:
            yield event
