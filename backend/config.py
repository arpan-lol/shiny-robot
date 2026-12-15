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


JOOBLE_PROVIDER_DAILY_QUOTA = 100  # Account limit confirmed by Jooble.
SERPAPI_PROVIDER_PAGE_SIZE = 10  # Google Jobs API does not accept a page-size override.
ANALYSIS_CONTEXT_SHARE_PERCENT = 70
MAX_CONCURRENT_EXTRACTIONS = 3
# Published Azure limits for GPT-5, GPT-5 mini and GPT-5 nano.
GPT5_CONTEXT_TOKENS = 400_000
GPT5_INPUT_TOKENS = 272_000


def analysis_input_token_limit(model_name: str) -> int:
    model = model_name.strip().lower()
    gpt5 = any(model == name or model.startswith(f"{name}-202") for name in ("gpt-5", "gpt-5-mini", "gpt-5-nano"))
    if os.getenv("SCOUT_ANALYSIS_CONTEXT_TOKENS"):
        context = _positive_env("SCOUT_ANALYSIS_CONTEXT_TOKENS", GPT5_CONTEXT_TOKENS)
    elif gpt5:
        context = GPT5_CONTEXT_TOKENS
    else:
        raise ValueError("Set SCOUT_ANALYSIS_CONTEXT_TOKENS for an unrecognized model or Azure deployment alias.")
    budget = context * ANALYSIS_CONTEXT_SHARE_PERCENT // 100
    return min(budget, GPT5_INPUT_TOKENS) if gpt5 else budget

DEFAULT_TARGET_POSTINGS = 200
PREFERENCE_RETENTION_DAYS = 365
MAX_EXPLORED_TARGET_MULTIPLIER = 5
GPT5_REFERENCE_RUN_USD = 2.0
GPT5_FINAL_PASS_USD = 0.05
# Published standard GPT-5 rates per million tokens and provider output limit.
GPT5_REFERENCE_INPUT_USD = 1.25
GPT5_REFERENCE_OUTPUT_USD = 10.0
GPT5_OUTPUT_TOKENS = 128_000
MIN_CLARIFICATION_QUESTIONS = 1
MAX_CLARIFICATION_QUESTIONS = 3
MIN_COMPARABLE_PAY_POSTINGS = 2
PAY_HOURS_PER_WEEK = 40
PAY_DAYS_PER_WEEK = 5
MIN_CORROBORATING_EMPLOYERS = 2
MIN_REPEATED_EVIDENCE_POSTINGS = 2
MAX_SEARCH_BROADENINGS = 2  # Assessment requirement for broader queries.
