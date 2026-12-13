"""Run an explicitly selected Apify job-search Actor."""

import math
from dataclasses import dataclass, field
from urllib.parse import urlencode

from backend.services.job_source import JobPage, JobSourceError, JobSourceUnavailable
from backend.services.provider_http import link, post_json, text
from backend.types.retrieval import Cohort, Job

GOOGLE_JOBS_ACTOR = "automatic/google-jobs-scraper"
CAREER_SITE_ACTOR = "atsfeed/ats-job-search"
SUPPORTED_ACTORS = frozenset({GOOGLE_JOBS_ACTOR, CAREER_SITE_ACTOR})


@dataclass(frozen=True)
class ApifyClient:
    api_token: str = field(repr=False)
    actor_id: str
    max_total_charge_usd: float
    page_size: int

    def supports_country(self, country: str) -> bool:
        return country.isascii() and country.isalpha() and len(country) == 2

    async def page(self, keywords: str, cohort: Cohort) -> JobPage:
        actor_id = self.actor_id.replace("~", "/")
        if (
            not self.api_token or actor_id not in SUPPORTED_ACTORS
            or not math.isfinite(self.max_total_charge_usd) or self.max_total_charge_usd <= 0
        ):
            raise JobSourceUnavailable("Apify requires a token, a supported Actor and a spending cap.")

        country = cohort["country"]
        location = cohort["location"]
        if actor_id == GOOGLE_JOBS_ACTOR:
            body = {"queries": [keywords], "countryCode": country, "maxResultsPerQuery": self.page_size}
            if location:
                body["location"] = location
        else:
            body = {"titleKeywords": [keywords], "locations": [location or country.upper()], "maxResults": self.page_size}
        options = urlencode({"maxTotalChargeUsd": self.max_total_charge_usd, "restartOnError": "false"})
        path = f"/v2/acts/{actor_id.replace('/', '~')}/run-sync-get-dataset-items?{options}"
        rows = await post_json("apify", "api.apify.com", path, body, secret=self.api_token, authenticated=True)
        if not isinstance(rows, list):
            raise JobSourceError("Apify did not return a usable job dataset.")
        jobs = [job for row in rows if (job := _job_from_row(row, actor_id)) is not None]
        return JobPage(jobs, len(rows) - len(jobs), None)


def _job_from_row(row: object, actor_id: str) -> Job | None:
    if not isinstance(row, dict) or not (title := text(row.get("title"))):
        return None
    if actor_id == GOOGLE_JOBS_ACTOR:
        identifier = text(row.get("jobId"))
        url = link(row.get("applyUrl")) or link(row.get("googleJobsUrl"))
        source = text(row.get("via"))
        created = text(row.get("postedAt"))
        # Both integrations read the same Google Jobs ID.
        job_id = identifier
    else:
        identifier = text(row.get("id"))
        url = link(row.get("jobUrl")) or link(row.get("applyUrl"))
        source = text(row.get("source"))
        created = text(row.get("postedDate"))
        job_id = f"apify:{identifier}" if identifier else None
    if not job_id:
        return None
    return Job(
        id=job_id,
        title=title,
        company=text(row.get("company")),
        location=text(row.get("location")),
        source=source or "Apify",
        url=url,
        created=created,
        description=text(row.get("description")),
    )
