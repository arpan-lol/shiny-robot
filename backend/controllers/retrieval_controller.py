"""Construct the retrieval controller with process-local checkpoint state."""

import os
from functools import cache

from backend.config import APIFY_CALL_BUDGET, JOOBLE_CALL_BUDGET
from backend.services.apify_service import ApifyClient, INDEED_ACTOR, LINKEDIN_ACTOR, NAUKRI_ACTOR, SUPPORTED_ACTORS
from backend.services.employer_feeds import EmployerFeedsClient
from backend.services.jooble_service import JoobleClient
from backend.services.model_service import configured_search_model
from backend.services.parallel_search import SearchProvider
from backend.services.retrieval_service import RetrievalService
from backend.services.serpapi_service import SerpApiClient
from backend.services.trace_service import TraceStore


SOURCE_LABELS = {
    "SerpApi": "Google Jobs · SerpApi",
    "Employer feeds": "Employer feeds · Greenhouse, Ashby, Lever",
    "Jooble": "Jooble",
    f"Apify · {LINKEDIN_ACTOR}": "LinkedIn · Apify",
    f"Apify · {INDEED_ACTOR}": "Indeed · Apify",
    f"Apify · {NAUKRI_ACTOR}": "Naukri · Apify",
}


async def retrieval_controller() -> RetrievalService:
    # Initialize on the event loop so concurrent requests share one checkpointer.
    return _configured_retrieval()


@cache
def _configured_retrieval() -> RetrievalService:
    api_key = os.getenv("SERPAPI_API_KEY", "").strip()
    source = SerpApiClient(api_key) if api_key else None
    providers = []
    if os.getenv("EMPLOYER_FEEDS_ENABLED", "true").strip().lower() == "true":
        providers.append(SearchProvider("Employer feeds", EmployerFeedsClient()))

    jooble_key = os.getenv("JOOBLE_API_KEY", "").strip()
    jooble_country = os.getenv("JOOBLE_COUNTRY", "").strip()
    jooble_domain = os.getenv("JOOBLE_DOMAIN", "").strip()
    if jooble_key and jooble_country and jooble_domain:
        client = JoobleClient(api_key=jooble_key, country=jooble_country, domain=jooble_domain)
        providers.append(SearchProvider("Jooble", client, JOOBLE_CALL_BUDGET))

    apify_token = os.getenv("APIFY_API_TOKEN", "").strip()
    actors = os.getenv("APIFY_ACTOR_IDS", "") or os.getenv("APIFY_ACTOR_ID", "")
    charge = os.getenv("APIFY_MAX_TOTAL_CHARGE_USD", "").strip()
    if apify_token and actors and charge:
        actor_ids = dict.fromkeys(actor.strip().replace("~", "/") for actor in actors.split(",") if actor.strip())
        for actor_id in actor_ids:
            if actor_id not in SUPPORTED_ACTORS:
                continue
            SOURCE_LABELS.setdefault(f"Apify · {actor_id}", f"Apify · {actor_id}")
            client = ApifyClient(api_token=apify_token, actor_id=actor_id, max_total_charge_usd=float(charge))
            providers.append(SearchProvider(f"Apify · {actor_id}", client, APIFY_CALL_BUDGET, budget_group="Apify"))
    database_url = os.getenv("DATABASE_URL", "").strip()
    trace_store = TraceStore(database_url) if database_url else None
    model = configured_search_model(trace_enabled=trace_store is not None)
    return RetrievalService(model, source, trace_store=trace_store, additional_sources=providers)
