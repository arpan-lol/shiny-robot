"""Search the Jooble REST API using a country-specific credential."""

from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import quote

from backend.services.job_source import JobPage, JobSourceError, JobSourceUnavailable
from backend.services.provider_http import link, post_json, text
from backend.types.retrieval import Cohort, Job

# Jooble page numbers start at one.
FIRST_PAGE = 1


@dataclass(frozen=True)
class JoobleClient:
    api_key: str = field(repr=False)
    country: str
    domain: str

    def supports_country(self, country: str) -> bool:
        return self.country == country

    async def page(self, keywords: str, cohort: Cohort) -> JobPage:
        country_domain = f"{self.country}.jooble.org"
        domains = {"jooble.org", country_domain} if self.country == "us" else {country_domain}
        if not self.api_key or self.domain not in domains or not self.supports_country(cohort["country"]):
            raise JobSourceUnavailable("Jooble requires a key and matching regional domain for this location.")

        page, rows_seen = FIRST_PAGE, 0
        if cursor := cohort.get("cursor"):
            page_text, rows_seen_text = cursor.split(":", 1)
            page, rows_seen = int(page_text), int(rows_seen_text)
        document = await post_json(
            "jooble", self.domain, f"/api/{quote(self.api_key, safe='')}",
            {
                "keywords": keywords,
                "location": cohort["location"] or cohort["label"],
                "page": page,
            },
            secret=self.api_key,
            trace_path="/api/[REDACTED]",
        )
        rows = document.get("jobs") if isinstance(document, dict) else None
        if not isinstance(rows, list):
            raise JobSourceError("Jooble did not return a usable search response.")
        total = document.get("totalCount")
        rows_seen += len(rows)
        has_more = bool(rows) and isinstance(total, int) and rows_seen < total
        jobs = [job for row in rows if (job := _job_from_row(row)) is not None]
        return JobPage(jobs, len(rows) - len(jobs), f"{page + 1}:{rows_seen}" if has_more else None)


def _job_from_row(row: object) -> Job | None:
    if not isinstance(row, dict) or not (title := text(row.get("title"))):
        return None
    identifier = row.get("id")
    job_id = str(identifier) if type(identifier) is int else text(identifier)
    if not job_id:
        return None
    description = text(row.get("snippet"))
    if description:
        parser = _Snippet()
        try:
            parser.feed(description)
            parser.close()
            description = text("".join(parser.parts))
        except AssertionError:
            # An invalid HTML declaration should not discard the posting.
            pass
    return Job(
        id=f"jooble:{job_id}",
        title=title,
        company=text(row.get("company")),
        location=text(row.get("location")),
        source=text(row.get("source")) or "Jooble",
        url=link(row.get("link")),
        description=description,
        advertised_pay=text(row.get("salary")),
    )


class _Snippet(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"br", "li", "p"}:
            self.parts.append("\n")
