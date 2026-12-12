"""Shared contract for paged job sources."""

from dataclasses import dataclass
from typing import Protocol

from backend.types.retrieval import Cohort, Job


class JobSourceError(Exception):
    """A source failure with a message safe to display."""


class JobSourceUnavailable(JobSourceError):
    """The source cannot currently be used."""


@dataclass(frozen=True)
class JobPage:
    jobs: list[Job]
    invalid_rows: int
    next_cursor: str | None


class JobSource(Protocol):
    def supports_country(self, country: str) -> bool: ...

    async def page(self, keywords: str, cohort: Cohort) -> JobPage: ...
