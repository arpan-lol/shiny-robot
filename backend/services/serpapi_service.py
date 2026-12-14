"""Retrieve job listings from SerpApi's Google Jobs endpoint."""

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http import HTTPStatus
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode, urlsplit

from backend.services.employer_feeds import country_name
from backend.services.job_source import JobPage, JobSourceError, JobSourceUnavailable
from backend.services.trace_service import trace_event, trace_is_active
from backend.types.retrieval import Cohort, Job

# Country codes published at https://serpapi.com/google-jobs-countries.
COUNTRIES = frozenset((
    "ae ag ai ao ar as at be bf bh bi bj bo br bs bz ca cd cf cg ch ci cl cm co cr cu cv de dj dk dm do dz "
    "ec eg es fr ga gb gh gm gr gt gy hk hn ht id in iq it jm jo jp kw lk ly ma ml mu mx my mz na ng ni nl "
    "om pa pe ph pk pr ps pt py qa ru rw sa sg sl sn sr st sv td tg th tn tt tw ug uk us uy vc ve vi vn za zm zw"
).split())

_POSTING_AGE = re.compile(r"(\d+) (minute|hour|day|week)s? ago", re.IGNORECASE)


@dataclass(frozen=True)
class SerpApiClient:
    api_key: str = field(repr=False)

    def supports_country(self, country: str) -> bool:
        return country in COUNTRIES

    async def page(self, keywords: str, cohort: Cohort) -> JobPage:
        country = cohort["country"]
        location = cohort["location"]
        cursor = cohort.get("cursor")
        params = {
            "engine": "google_jobs",
            "api_key": self.api_key,
            "gl": country,
            "q": f"{keywords} in {location}" if location else keywords,
        }
        if location and cohort["kind"] != "unstructured":
            params["location"] = f"{location}, {country_name(country.upper())}"
        if cursor:
            params["next_page_token"] = cursor
        document = await _get_json(params)
        metadata = _object(document.get("search_metadata"))
        observed_at = _search_timestamp(metadata)
        rows = document.get("jobs_results")
        if rows is None and metadata.get("status") == "Success":
            rows = []
        if not isinstance(rows, list):
            raise JobSourceError("Google Jobs did not return a usable search response.")
        jobs = [job for row in rows if (job := _job_from_row(row, observed_at)) is not None]
        next_cursor = _text(_object(document.get("serpapi_pagination")).get("next_page_token"))
        if next_cursor == cursor:
            next_cursor = None
        return JobPage(jobs, len(rows) - len(jobs), next_cursor)


async def _get_json(params: dict[str, str]) -> dict:
    headers = {"Accept": "application/json"}
    path = "/search.json?" + urlencode(params)
    await trace_event("serpapi.request", {"method": "GET", "url": f"https://serpapi.com{path}", "headers": headers})
    try:
        status, response_headers, body = await asyncio.to_thread(_get_response, path, headers, trace_is_active())
        await trace_event("serpapi.response", {"status": status, "headers": response_headers, "body": body})
        if status in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            raise JobSourceUnavailable("SerpApi rejected the configured key.")
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            raise JobSourceUnavailable("SerpApi reports a rate or quota limit. Check the free-plan dashboard.")
        if status != HTTPStatus.OK:
            raise JobSourceError(f"SerpApi returned HTTP {status}.")
        if isinstance(body, Exception):
            raise body
        document = json.loads(body)
    except (HTTPException, OSError, ValueError) as error:
        await trace_event("serpapi.error", error)
        raise JobSourceError("The SerpApi response could not be read.") from None

    if not isinstance(document, dict) or _object(document.get("search_metadata")).get("status") == "Error":
        raise JobSourceError("SerpApi could not complete the search.")
    return document


def _get_response(path: str, headers: dict[str, str], capture_errors: bool) -> tuple[int, dict[str, str], bytes | Exception]:
    connection = HTTPSConnection("serpapi.com")
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        body = b""
        if response.status == HTTPStatus.OK or capture_errors:
            try:
                body = response.read()
            except (HTTPException, OSError, ValueError) as error:
                return response.status, dict(response.getheaders()), error
        return response.status, dict(response.getheaders()), body
    finally:
        connection.close()


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _link(value: object) -> str | None:
    if url := _text(value):
        try:
            parsed = urlsplit(url)
            if parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.username:
                return url
        except ValueError:
            pass
    return None


def _search_timestamp(metadata: dict) -> datetime | None:
    for key in ("processed_at", "created_at"):
        if timestamp := _text(metadata.get(key)):
            if timestamp.endswith(" UTC"):
                timestamp = timestamp.removesuffix(" UTC") + "+00:00"
            try:
                parsed = datetime.fromisoformat(timestamp)
            except ValueError:
                continue
            if parsed.tzinfo is not None:
                return parsed
    return None


def _posting_date(posted_at: object, observed_at: datetime | None) -> str | None:
    if not (label := _text(posted_at)):
        return None
    try:
        return datetime.fromisoformat(label).date().isoformat()
    except ValueError:
        pass
    # Relative ages are display estimates and must use the provider snapshot time,
    # including for responses served from cache. Leave open-ended ages unknown.
    if observed_at is None or not (age := _POSTING_AGE.fullmatch(label)):
        return None
    amount, unit = age.groups()
    try:
        return (observed_at - timedelta(**{unit.lower() + "s": int(amount)})).date().isoformat()
    except (OverflowError, ValueError):
        return None


def _job_from_row(value: object, observed_at: datetime | None = None) -> Job | None:
    row = _object(value)
    job_id = _text(row.get("job_id"))
    title = _text(row.get("title"))
    if not job_id or not title:
        return None
    options = row.get("apply_options")
    url = _link(row.get("source_link"))
    if not url and isinstance(options, list):
        url = next((link for option in options if (link := _link(_object(option).get("link")))), None)
    return Job(
        id=job_id,
        title=title,
        company=_text(row.get("company_name")),
        location=_text(row.get("location")),
        description=_text(row.get("description")),
        source=_text(row.get("via")) or "Google Jobs",
        logo=_link(row.get("thumbnail")),
        url=url or _link(row.get("share_link")),
        created=_posting_date(_object(row.get("detected_extensions")).get("posted_at"), observed_at),
    )
