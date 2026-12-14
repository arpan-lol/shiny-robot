"""Keep a live run's user controls separate from the saved report."""

import asyncio
from contextvars import ContextVar


class RunControl:
    def __init__(self) -> None:
        self.ready = asyncio.Event()
        self.ready.set()
        self.lock = asyncio.Lock()
        self.finishing = False
        self.finalizing = False

    async def wait(self) -> bool:
        await self.ready.wait()
        return not self.finishing


run_control: ContextVar[RunControl | None] = ContextVar("run_control", default=None)


async def continue_retrieval() -> bool:
    control = run_control.get()
    return control is None or await control.wait()
