"""Server entrypoint for Talent Market Scout."""

from fastapi import FastAPI

from backend.routes.health import router as health_router

app = FastAPI(title="Talent Market Scout")
app.include_router(health_router)
