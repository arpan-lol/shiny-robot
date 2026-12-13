"""Encode application events as browser-readable Server-Sent Events."""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from fastapi.sse import ServerSentEvent

from backend.services.analysis_service import public_analysis


async def server_sent_events(
    events: AsyncGenerator[tuple[str, dict], None],
) -> AsyncGenerator[ServerSentEvent, None]:
    async with aclosing(events):
        async for name, payload in events:
            if name == "analysis":
                payload = public_analysis(payload)
            yield ServerSentEvent(event=name, data=payload)
