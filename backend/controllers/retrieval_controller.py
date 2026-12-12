"""Construct the retrieval controller with process-local checkpoint state."""

import os
from functools import cache
from pathlib import Path

from dotenv import load_dotenv

from backend.services.adzuna_service import AdzunaClient
from backend.services.model_service import configured_search_model
from backend.services.retrieval_service import RetrievalService


async def retrieval_controller() -> RetrievalService:
    # Initialize on the event loop so concurrent requests share one checkpointer.
    return _configured_retrieval()


@cache
def _configured_retrieval() -> RetrievalService:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    app_id = os.getenv("ADZUNA_APP_ID", "").strip()
    app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
    adzuna = AdzunaClient(app_id, app_key) if app_id and app_key else None
    return RetrievalService(configured_search_model(), adzuna)
