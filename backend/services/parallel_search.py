"""Run enabled provider searches in parallel and track per-location progress."""

import asyncio
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from time import perf_counter

from backend.config import POSTING_TARGET
from backend.public_errors import SOURCE_FAILED, SOURCE_UNAVAILABLE
from backend.services.job_source import JobPage, JobSource, JobSourceUnavailable
from backend.services.trace_service import trace_event
from backend.types.retrieval import Cohort, Job, SourceProgress


@dataclass(frozen=True)
class SearchProvider:
    name: str
    source: JobSource
    request_budget: int | None = None
    budget_group: str | None = None


@dataclass
class ProviderPass:
    pages: list[tuple[Cohort, JobPage]]
    progress: SourceProgress
    errors: list[str]


def eligible(provider: SearchProvider, cohorts: list[Cohort], progress: SourceProgress, *, broaden: bool = False) -> list[Cohort]:
    if progress.get("unavailable"):
        return []
    areas = progress.get("areas", {})
    candidates = [
        cohort for cohort in cohorts
        if provider.source.supports_country(cohort["country"])
        and (broaden or areas.get(cohort["label"], {}).get("has_more", True))
    ]
    # Areas with fewer previous requests get first access to the shared slots.
    candidates.sort(key=lambda area: areas.get(area["label"], {}).get("attempts", 0))
    if provider.request_budget is None:
        return candidates
    remaining = provider.request_budget - progress.get("attempts", 0)
    return candidates[:max(0, remaining)]


async def fetch_provider(
    provider: SearchProvider,
    keywords: str,
    candidates: list[Cohort],
    progress: SourceProgress,
    *,
    broaden: bool = False,
) -> ProviderPass:
    started = perf_counter()
    areas = {name: value.copy() for name, value in progress.get("areas", {}).items()}
    if broaden:
        for value in areas.values():
            value.update(cursor=None, has_more=True)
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
        area.update(cursor=page.next_cursor, has_more=page.next_cursor is not None)
        jobs.append((cohort, page))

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
        for cohort in scheduled:
            count(cohort)
        try:
            for cohort, page in zip(scheduled, await batch_pages(keywords, scheduled), strict=True):
                accept(cohort, page)
        except Exception as error:
            for cohort in scheduled:
                await fail(cohort, error)
    else:
        for cohort in scheduled:
            count(cohort)
            try:
                accept(cohort, await provider.source.page(keywords, cohort))
            except Exception as error:
                await fail(cohort, error)
                if next_progress.get("unavailable"):
                    break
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


def plan_requests(
    providers: list[SearchProvider], cohorts: list[Cohort],
    progress: dict[str, SourceProgress], *, broaden: bool = False,
) -> dict[str, list[Cohort]]:
    candidates = {
        provider.name: eligible(provider, cohorts, progress.get(provider.name, {}), broaden=broaden)
        for provider in providers
    }
    result = {}
    groups: dict[str, list[SearchProvider]] = {}
    for provider in providers:
        if provider.budget_group:
            groups.setdefault(provider.budget_group, []).append(provider)
        else:
            result[provider.name] = candidates[provider.name]
    for group in groups.values():
        attempts = {item.name: progress.get(item.name, {}).get("attempts", 0) for item in group}
        market_attempts = {
            area["label"]: sum(
                progress.get(item.name, {}).get("areas", {}).get(area["label"], {}).get("attempts", 0)
                for item in group
            )
            for area in cohorts
        }
        remaining = (group[0].request_budget or 0) - sum(attempts.values())
        options = [(item.name, area) for item in group for area in candidates[item.name]]
        while options and remaining > 0:
            choice = min(options, key=lambda item: (market_attempts[item[1]["label"]], attempts[item[0]]))
            name, area = choice
            result.setdefault(name, []).append(area)
            market_attempts[area["label"]] += 1
            attempts[name] += 1
            remaining -= 1
            options.remove(choice)
    return result


async def fetch_parallel(
    providers: list[SearchProvider], keywords: str, cohorts: list[Cohort],
    progress: dict[str, SourceProgress], *, broaden: bool = False,
) -> list[ProviderPass]:
    plan = plan_requests(providers, cohorts, progress, broaden=broaden)
    return await asyncio.gather(*(
        fetch_provider(provider, keywords, plan.get(provider.name, []), progress.get(provider.name, {}), broaden=broaden)
        for provider in providers
    ))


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
    posting_count: int, *, broaden: bool = False,
) -> bool:
    return posting_count < POSTING_TARGET and any(plan_requests(providers, cohorts, progress, broaden=broaden).values())
