"""Server entrypoint for Talent Market Scout."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import public_errors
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


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": public_errors.INVALID_REQUEST})


@app.exception_handler(StarletteHTTPException)
async def http_error(_request: Request, error: StarletteHTTPException) -> JSONResponse:
    message = {
        404: public_errors.RUN_NOT_FOUND,
        409: public_errors.ACTION_CONFLICT,
        503: public_errors.SERVICE_UNAVAILABLE,
    }.get(error.status_code, public_errors.REQUEST_FAILED)
    return JSONResponse(status_code=error.status_code, content={"detail": message}, headers=error.headers)


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, error: Exception) -> JSONResponse:
    logger.error("Unhandled request failure (%s)", type(error).__name__)
    return JSONResponse(status_code=500, content={"detail": public_errors.REQUEST_FAILED})


app.include_router(health_router)
app.include_router(retrieval_router)
