"""Search public employer job boards without an account."""

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from httpx2 import AsyncClient, HTTPError

from backend.services.job_source import JobPage, JobSourceError
from backend.services.provider_http import link, text
from backend.services.trace_service import trace_event, trace_is_active
from backend.types.retrieval import Cohort, Job

_ENDPOINTS = {
    "Greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "Ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
    "Lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
}
_QUERY_OPERATORS = {"and", "for", "a", "an", "the"}
_HTML_BREAKS = {"p", "br", "li", "div", "section", "h1", "h2", "h3", "h4", "tr"}


@dataclass(frozen=True)
class _Board:
    provider: str
    slug: str
    company: str


@cache
def _registry() -> dict:
    return json.loads(Path(__file__).with_name("employer_boards.json").read_text(encoding="utf-8"))


@cache
def _country_codes_by_name() -> dict[str, str]:
    return {name.casefold(): code.lower() for code, name in _registry()["geography"]["countries"].items()}


def country_code(value: str | None) -> str | None:
    if value is None:
        return None
    return _country_codes_by_name().get(value.strip().casefold(), value)


def country_name(value: str) -> str:
    place, separator, code = value.rpartition(", ")
    names = _registry()["geography"]["countries"]
    return place + separator + names.get(code, code) if code.isupper() else value


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden = tag
        elif tag in _HTML_BREAKS and self.hidden is None:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == self.hidden:
            self.hidden = None
        elif tag in _HTML_BREAKS and self.hidden is None:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.hidden is None:
            self.parts.append(data)


def _plain(content: object) -> str | None:
    if not (html := text(content)):
        return None
    html = unescape(html)
    parser = _TextParser()
    try:
        parser.feed(html)
        parser.close()
    except AssertionError:
        # Some legacy descriptions contain malformed HTML declarations.
        return html
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip()) or None


def _normalized(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in decomposed if not unicodedata.combining(c))))


def _category(row: dict) -> dict:
    return row["categories"] if isinstance(row.get("categories"), dict) else {}


def _locations(board: _Board, row: dict) -> list[str]:
    location = row.get("location")
    if board.provider == "Greenhouse":
        names = [location.get("name")] if isinstance(location, dict) else []
    elif board.provider == "Ashby":
        names = [location]
        secondary = row.get("secondaryLocations")
        if isinstance(secondary, list):
            names.extend(item.get("location") for item in secondary if isinstance(item, dict))
    else:
        categories = _category(row)
        names = [categories.get("location")]
        extra = categories.get("allLocations")
        if isinstance(extra, list):
            names.extend(extra)
    return list(dict.fromkeys(name for value in names if (name := text(value))))


def _matches_location(location: str, cohort: Cohort, geography: dict) -> bool:
    normalized = f" {_normalized(location)} "
    if requested := cohort["location"]:
        # City cohorts include the region after the city. Job boards sometimes publish only the city.
        place = _normalized(requested if cohort["kind"] == "state" else requested.partition(",")[0])
        variants = geography["places"].get(place, [place])
    else:
        country = cohort["country"].upper()
        name = geography["countries"].get(country)
        variants = [_normalized(name)] if name else []
        variants.extend(geography["country_aliases"].get(country, []))
    return any(variant and f" {variant} " in normalized for variant in variants)


def _matches_area(board: _Board, row: dict, locations: list[str], cohort: Cohort, geography: dict) -> bool:
    if not cohort["location"] and board.provider == "Lever":
        if (country := text(row.get("country"))) and country.casefold() == cohort["country"].casefold():
            return True
    return any(_matches_location(location, cohort, geography) for location in locations)


def _title_score(job: Job, alternatives: list[set[str]]) -> int | None:
    if not alternatives:
        return 0
    title_terms = set(_normalized(job.title).split())
    all_terms = title_terms | set(_normalized(job.description or "").split())
    scores = [len(terms & title_terms) for terms in alternatives if terms <= all_terms and terms & title_terms]
    return max(scores, default=None)


def _job(board: _Board, row: dict, locations: list[str]) -> Job | None:
    if board.provider == "Greenhouse":
        identifier = row.get("id")
        title, url = text(row.get("title")), link(row.get("absolute_url"))
        description = _plain(row.get("content"))
        published = text(row.get("first_published"))
    elif board.provider == "Ashby":
        url = link(row.get("jobUrl")) or link(row.get("applyUrl"))
        identifier = text(row.get("id")) or url
        title = text(row.get("title"))
        description = text(row.get("descriptionPlain")) or _plain(row.get("descriptionHtml"))
        published = text(row.get("publishedAt"))
    else:
        identifier = text(row.get("id"))
        title = text(row.get("text"))
        url = link(row.get("hostedUrl")) or link(row.get("applyUrl"))
        sections = [
            text(row.get("descriptionPlain")) or _plain(row.get("description")),
            text(row.get("additionalPlain")) or _plain(row.get("additional")),
        ]
        if isinstance(row.get("lists"), list):
            sections.extend(
                "\n".join(part for part in (text(item.get("text")), _plain(item.get("content"))) if part)
                for item in row["lists"] if isinstance(item, dict)
            )
        description = "\n\n".join(section for section in sections if section) or None
        published = None
    if not isinstance(identifier, (str, int)) or not identifier or not title:
        return None
    return Job(
        id=f"{board.provider.casefold()}:{board.slug}:{identifier}",
        title=title,
        company=board.company,
        location="; ".join(locations) or None,
        description=description,
        source=board.provider,
        url=url,
        created=published,
    )


async def _read_board(client: AsyncClient, board: _Board) -> list | None:
    endpoint = _ENDPOINTS[board.provider].format(slug=quote(board.slug, safe=""))
    try:
        response = await client.get(endpoint)
        response.raise_for_status()
        document = response.json()
        rows = document
        if isinstance(document, dict) and board.provider != "Lever":
            rows = document.get("jobs")
    except (HTTPError, ValueError) as error:
        await trace_event("employer_board.error", {"url": endpoint, "error": type(error).__name__})
        return None
    if not isinstance(rows, list):
        await trace_event("employer_board.error", {"url": endpoint, "error": "invalid job list"})
        return None
    return rows


class EmployerFeedsClient:
    """Read each configured board once per pass and match its jobs to all selected areas."""

    def __init__(self) -> None:
        self._geography = _registry()["geography"]
        self._boards = [_Board(**entry) for entry in _registry()["boards"]]

    def supports_country(self, country: str) -> bool:
        return country.upper() in self._geography["countries"]

    async def page(self, keywords: str, cohort: Cohort) -> JobPage:
        return (await self.pages(keywords, [cohort]))[0]

    async def pages(self, keywords: str, cohorts: list[Cohort]) -> list[JobPage]:
        if not cohorts:
            return []
        alternatives = [
            terms for phrase in re.split(r"\bor\b|\|", keywords, flags=re.IGNORECASE)
            if (terms := set(_normalized(phrase).split()) - _QUERY_OPERATORS)
        ]
        ranked: list[list[tuple[int, Job]]] = [[] for _ in cohorts]
        async with AsyncClient() as client:
            board_rows = await asyncio.gather(*(_read_board(client, board) for board in self._boards))
        if all(rows is None for rows in board_rows):
            raise JobSourceError("Employer career boards could not be read.")
        for board, rows in zip(self._boards, board_rows, strict=True):
            if rows is None:
                continue
            matches = []
            for row in rows:
                if not isinstance(row, dict) or row.get("isListed") is False:
                    continue
                locations = _locations(board, row)
                areas = [
                    index for index, cohort in enumerate(cohorts)
                    if _matches_area(board, row, locations, cohort, self._geography)
                ]
                if not areas or (job := _job(board, row, locations)) is None:
                    continue
                if (score := _title_score(job, alternatives)) is None:
                    continue
                for index in areas:
                    ranked[index].append((score, job))
                if trace_is_active():
                    matches.append(row)
            if matches:
                await trace_event("employer_board.matches", {
                    "provider": board.provider, "board": board.slug, "rows": matches,
                })
        return [
            JobPage([job for _, job in sorted(jobs, key=lambda item: -item[0])], 0, None)
            for jobs in ranked
        ]
