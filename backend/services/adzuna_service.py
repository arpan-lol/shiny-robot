"""Retrieve a provider-sized page of real Adzuna job ads over HTTPS."""

import asyncio
import json
from dataclasses import dataclass, field
from http import HTTPStatus
from http.client import HTTPException, HTTPSConnection
from math import isfinite
from urllib.parse import urlencode, urlsplit

from pydantic import ValidationError

from backend.types.retrieval import Cohort, Job, SearchTerms

COUNTRIES = frozenset("gb us at au be br ca ch de es fr in it mx nl nz pl sg za".split())


class AdzunaError(Exception):
    """Failure safe to report without exposing credentials or a request URL."""


class AdzunaUnavailable(AdzunaError):
    """Adzuna access needs to be configured or corrected."""


@dataclass(frozen=True)
class JobPage:
    jobs: list[Job]
    row_count: int
    total: int | None
    invalid_rows: int = 0


@dataclass(frozen=True)
class AdzunaClient:
    app_id: str = field(repr=False)
    app_key: str = field(repr=False)

    async def page(self, terms: SearchTerms, cohort: Cohort) -> JobPage:
        if terms.country not in COUNTRIES:
            raise AdzunaError("Adzuna does not cover the requested country.")

        params = {
            "app_id": self.app_id,
            "app_key": self.app_key,
            "what": terms.keywords,
        }
        if cohort["location"] is not None:
            params["where"] = cohort["location"]
        if cohort["distance"] is not None:
            params["distance"] = str(cohort["distance"])

        path = f"/v1/api/jobs/{terms.country}/search/{cohort['next_page']}?{urlencode(params)}"
        document = await asyncio.to_thread(_get_json, path)
        rows = document.get("results")
        if not isinstance(rows, list):
            raise AdzunaError("Adzuna returned a response without a job list.")
        jobs = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                jobs.append(_job_from_row(row))
            except ValidationError:
                continue
        total = document.get("count")
        if type(total) is not int or total < 0:
            total = None
        return JobPage(jobs, len(rows), total, invalid_rows=len(rows) - len(jobs))


def _get_json(path: str) -> dict:
    connection = HTTPSConnection("api.adzuna.com")
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            raise AdzunaUnavailable("Adzuna rejected the configured credentials.")
        if response.status == HTTPStatus.TOO_MANY_REQUESTS:
            raise AdzunaError("Adzuna is rate limiting requests.")
        if response.status != HTTPStatus.OK:
            raise AdzunaError(f"Adzuna returned HTTP {response.status}.")
        document = json.loads(response.read())
    except (HTTPException, OSError, ValueError):
        raise AdzunaError("The Adzuna search response could not be read.") from None
    finally:
        connection.close()

    if not isinstance(document, dict):
        raise AdzunaError("Adzuna returned an unexpected response format.")
    return document


def _display_name(value: object) -> str | None:
    if isinstance(value, dict) and isinstance(value.get("display_name"), str):
        return value["display_name"]
    return None


def _job_url(value: object) -> str | None:
    if isinstance(value, str):
        try:
            parsed = urlsplit(value)
            if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username:
                return value
        except ValueError:
            pass
    return None


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _optional_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if isfinite(number) else None


def _predicted(value: object) -> bool | None:
    if value in (1, "1"):
        return True
    if value in (0, "0"):
        return False
    return None


def _job_from_row(row: dict) -> Job:
    return Job(
        id=row.get("id"),
        title=row.get("title"),
        company=_display_name(row.get("company")),
        location=_display_name(row.get("location")),
        url=_job_url(row.get("redirect_url")),
        description=_optional_text(row.get("description")),
        salary_min=_optional_number(row.get("salary_min")),
        salary_max=_optional_number(row.get("salary_max")),
        salary_predicted=_predicted(row.get("salary_is_predicted")),
        created=_optional_text(row.get("created")),
        latitude=_optional_number(row.get("latitude")),
        longitude=_optional_number(row.get("longitude")),
    )
