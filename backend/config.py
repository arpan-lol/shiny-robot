"""Configured product limits and documented upstream limits."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def _positive_env(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive.")
    return value


POSTING_TARGET = _positive_env("SCOUT_POSTING_TARGET", 20)
SERPAPI_CALL_BUDGET = _positive_env("SERPAPI_CALL_BUDGET", 5)
JOOBLE_CALL_BUDGET = _positive_env("JOOBLE_CALL_BUDGET", 5)
APIFY_CALL_BUDGET = _positive_env("APIFY_CALL_BUDGET", 5)
JOOBLE_PROVIDER_DAILY_QUOTA = 100  # Account limit confirmed by Jooble.
SERPAPI_PROVIDER_PAGE_SIZE = 10  # Google Jobs API does not accept a page-size override.
SOURCE_PAGE_SIZE = _positive_env("SCOUT_SOURCE_PAGE_SIZE", SERPAPI_PROVIDER_PAGE_SIZE)
ANALYSIS_BATCH_SIZE = _positive_env("SCOUT_ANALYSIS_BATCH_SIZE", 200)
MAX_SEARCH_BROADENINGS = 2  # Assignment limit.
MIN_CLARIFICATION_QUESTIONS = 1
MAX_CLARIFICATION_QUESTIONS = 3
MIN_COMPARABLE_PAY_POSTINGS = 2
MIN_CORROBORATING_EMPLOYERS = 2
MIN_REPEATED_EVIDENCE_POSTINGS = 2
