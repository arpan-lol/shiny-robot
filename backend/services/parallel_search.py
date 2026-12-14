"""Run enabled provider searches in parallel and track per-location progress."""

import asyncio
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from time import perf_counter

from backend.public_errors import SOURCE_FAILED, SOURCE_UNAVAILABLE
from backend.services.job_source import JobPage, JobSource, JobSourceUnavailable
from backend.services.run_control import continue_retrieval
from backend.services.trace_service import trace_event
from backend.types.retrieval import Cohort, Job, SourceProgress


@dataclass(frozen=True)
class SearchProvider:
    name: str
    source: JobSource


@dataclass
class ProviderPass:
    pages: list[tuple[Cohort, JobPage]]
    progress: SourceProgress
    errors: list[str]


def eligible(provider: SearchProvider, cohorts: list[Cohort], progress: SourceProgress) -> list[Cohort]:
    if progress.get("unavailable"):
        return []
    areas = progress.get("areas", {})
    candidates = [
        cohort for cohort in cohorts
        if provider.source.supports_country(cohort["country"])
        and areas.get(cohort["label"], {}).get("has_more", True)
    ]
    return candidates


async def fetch_provider(
    provider: SearchProvider,
    keywords: str,
    candidates: list[Cohort],
    progress: SourceProgress,
    on_page: Callable[[SearchProvider, Cohort, JobPage], None],
) -> ProviderPass:
    started = perf_counter()
    areas = {name: value.copy() for name, value in progress.get("areas", {}).items()}
    next_progress = {**progress, "areas": areas}
    jobs = []
    errors = []
    scheduled = []
    for cohort in candidates:
        area = areas.setdefault(cohort["label"], {"attempts": 0, "cursor": None, "has_more": True})
        scheduled.append({**cohort, "cursor": area["cursor"]})

    def count(cohort: Cohort) -> None:
        next_progress["attempts"] = next_progress.get("attempts", 0) + 1
        areas[cohort["label"]]["attempts"] += 1

    def accept(cohort: Cohort, page: JobPage) -> None:
        area = areas[cohort["label"]]
        cursor = page.next_cursor
        seen = area.get("seen_cursors", [])
        if cursor is not None and cursor in seen:
            errors.append(f"{provider.name} · {cohort['label']}: pagination repeated a cursor.")
            cursor = None
        if cursor is not None:
            area["seen_cursors"] = [*seen, cursor]
        area.update(cursor=cursor, has_more=cursor is not None)
        jobs.append((cohort, page))
        on_page(provider, cohort, page)

    async def fail(cohort: Cohort, error: Exception) -> None:
        areas[cohort["label"]]["has_more"] = False
        await trace_event("provider.search_failed", {"provider": provider.name, "area": cohort["label"], "error": error})
        unavailable = isinstance(error, JobSourceUnavailable)
        message = SOURCE_UNAVAILABLE if unavailable else SOURCE_FAILED
        errors.append(f"{provider.name} · {cohort['label']}: {message}")
        if unavailable:
            next_progress["unavailable"] = True

    batch_pages = getattr(provider.source, "pages", None)
    if batch_pages and scheduled:
        if not await continue_retrieval():
            return ProviderPass(jobs, next_progress, errors)
        for cohort in scheduled:
            count(cohort)
        try:
            completed = list(zip(scheduled, await batch_pages(keywords, scheduled), strict=True))
        except Exception as error:
            for cohort in scheduled:
                await fail(cohort, error)
        else:
            for cohort, page in completed:
                accept(cohort, page)
    else:
        for cohort in scheduled:
            if not await continue_retrieval():
                break
            count(cohort)
            try:
                page = await provider.source.page(keywords, cohort)
            except Exception as error:
                await fail(cohort, error)
                if next_progress.get("unavailable"):
                    break
            else:
                accept(cohort, page)
    if scheduled:
        await trace_event("provider.pass", {
            "provider": provider.name,
            "keywords": keywords,
            "markets": [cohort["label"] for cohort in scheduled],
            "attempts": next_progress.get("attempts", 0) - progress.get("attempts", 0),
            "elapsedSeconds": perf_counter() - started,
            "pages": [
                {"market": cohort["label"], "rows": len(page.jobs), "invalidRows": page.invalid_rows,
                 "hasMore": page.next_cursor is not None}
                for cohort, page in jobs
            ],
            "errors": errors,
        })
    return ProviderPass(jobs, next_progress, errors)


async def fetch_parallel(
    providers: list[SearchProvider], keywords: str, cohorts: list[Cohort],
    progress: dict[str, SourceProgress],
    on_page: Callable[[SearchProvider, Cohort, JobPage], None],
) -> list[ProviderPass]:
    async def fetch(provider: SearchProvider) -> ProviderPass:
        source_progress = progress.get(provider.name, {})
        return await fetch_provider(
            provider, keywords, eligible(provider, cohorts, source_progress), source_progress, on_page,
        )

    return await asyncio.gather(*(fetch(provider) for provider in providers))


def round_robin_rows(
    providers: list[SearchProvider], results: list[ProviderPass], cohorts: list[Cohort], existing: dict[str, dict],
) -> Iterator[tuple[str, str, Job]]:
    labels = [cohort["label"] for cohort in cohorts]
    labels.sort(key=lambda label: sum(label in job["cohorts"] for job in existing.values()))
    streams: dict[str, deque[tuple[str, Iterator[Job]]]] = {label: deque() for label in labels}
    for provider, result in zip(providers, results, strict=True):
        for cohort, page in result.pages:
            if page.jobs:
                streams[cohort["label"]].append((provider.name, iter(page.jobs)))
    while streams:
        for label in list(streams):
            options = streams[label]
            while options:
                name, jobs = options.popleft()
                if job := next(jobs, None):
                    options.append((name, jobs))
                    yield name, label, job
                    break
            else:
                del streams[label]


def has_search_capacity(
    providers: list[SearchProvider], cohorts: list[Cohort], progress: dict[str, SourceProgress],
) -> bool:
    return any(eligible(provider, cohorts, progress.get(provider.name, {})) for provider in providers)
