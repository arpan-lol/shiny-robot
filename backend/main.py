"""Server entrypoint for Talent Market Scout."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from backend.controllers.retrieval_controller import retrieval_controller
from backend.routes.health import router as health_router
from backend.routes.retrieval import router as retrieval_router, run_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        runs = await run_service(await retrieval_controller())
    except HTTPException as error:
        logger.warning("%s", error.detail)
        runs = None
    try:
        yield
    finally:
        if runs is not None:
            await runs.shutdown()


app = FastAPI(title="Talent Market Scout", lifespan=lifespan)
app.include_router(health_router)
app.include_router(retrieval_router)
