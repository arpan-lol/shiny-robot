"""Encode application events as browser-readable Server-Sent Events."""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from fastapi.sse import ServerSentEvent


async def server_sent_events(
    events: AsyncGenerator[tuple[str, dict], None],
) -> AsyncGenerator[ServerSentEvent, None]:
    async with aclosing(events):
        async for name, payload in events:
            yield ServerSentEvent(event=name, data=payload)
