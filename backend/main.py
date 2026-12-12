"""Server entrypoint for Talent Market Scout."""

from fastapi import FastAPI

from backend.routes.health import router as health_router
from backend.routes.retrieval import router as retrieval_router

app = FastAPI(title="Talent Market Scout")
app.include_router(health_router)
app.include_router(retrieval_router)
