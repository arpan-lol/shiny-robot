"""Construct the retrieval controller with process-local checkpoint state."""

import os
from functools import cache
from pathlib import Path

from dotenv import load_dotenv

from backend.services.model_service import configured_search_model
from backend.services.retrieval_service import RetrievalService
from backend.services.serpapi_service import SerpApiClient
from backend.services.trace_service import TraceStore


async def retrieval_controller() -> RetrievalService:
    # Initialize on the event loop so concurrent requests share one checkpointer.
    return _configured_retrieval()


@cache
def _configured_retrieval() -> RetrievalService:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    source = SerpApiClient(api_key) if api_key else None
    database_url = os.getenv("DATABASE_URL", "").strip()
    trace_store = TraceStore(database_url) if database_url else None
    model = configured_search_model(trace_enabled=trace_store is not None)
    return RetrievalService(model, source, trace_store=trace_store)
