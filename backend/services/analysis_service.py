"""Extract and verify evidence from the current retrieval snapshot."""

import asyncio
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
from html import escape
from itertools import combinations
from math import isfinite
from random import random
from statistics import mean, median, quantiles
from typing import Literal
from urllib.parse import quote as url_quote
from uuid import uuid4

import ijson
import tiktoken
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from openai import APIConnectionError
from openai._constants import INITIAL_RETRY_DELAY, MAX_RETRY_DELAY
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, ValidationError

from backend.config import (
    ANALYSIS_CONTEXT_SHARE_PERCENT,
    MAX_CONCURRENT_EXTRACTIONS,
    MIN_COMPARABLE_PAY_POSTINGS,
    MIN_CORROBORATING_EMPLOYERS,
    MIN_REPEATED_EVIDENCE_POSTINGS,
    PAY_DAYS_PER_WEEK,
    PAY_HOURS_PER_WEEK,
    analysis_input_token_limit,
)
from backend.services.model_service import azure_response_headers, without_transport_retries
from backend.services.model_budget import ModelBudgetExhausted, prepare_model_call, run_model_budget, uses_gpt5_reference_budget
from backend.services.employer_feeds import country_name
from backend.services.experience_evidence import recover_requirements
from backend.services.prompts.extraction import EXTRACTION_INSTRUCTIONS
from backend.services.prompts.outlook import OUTLOOK_INSTRUCTIONS
from backend.services.run_control import continue_retrieval, run_control
from backend.services.prompts.screening import SCREENING_INSTRUCTIONS
from backend.services.trace_service import extraction_batch_id, trace_event
from backend.types.retrieval import (
    AnalysisBrief,
    AnnualPayPoint,
    ClarificationRecord,
    ConsultantBrief,
    EmployerDemand,
    EvidenceConfidence,
    ExperienceByRoleLevel,
    ExperienceDistribution,
    ExperienceMinimumGroup,
    Finding,
    HiringDifficulty,
    HiringOutlook,
    HiringOutlookLabel,
    JobEvidence,
    NonBlank,
    ObservedDemand,
    PayDisclosure,
    PayKind,
    PayPeriod,
    QualificationComparison,
    Recommendations,
    ReportDimensions,
    ReportFinding,
    RetrievalState,
    RunNotes,
    SalaryBrief,
    SearchPlan,
    SalaryDistribution,
    SalaryGroup,
)


class AnalysisError(Exception):
    """An analysis failure with a message safe to display."""


class AnalysisUnavailable(AnalysisError):
    """The deployment cannot process this run until its configuration changes."""


def _clean_outlook_reason(reason: str) -> str:
    return re.sub(r"(?i)\bthis assessment is limited to the retrieved sample[.!]?", "", reason).strip()


MAX_MODEL_RETRIES = 2  # Existing outlook/SDK retry allowance, shared with extraction.


class PayObservation(JobEvidence):
    model_config = ConfigDict(allow_inf_nan=False)

    currency: NonBlank
    period: PayPeriod | None
    minimum: PositiveFloat | None
    maximum: PositiveFloat | None
    kind: PayKind = "range"
    hours_per_week: PositiveFloat | None = None
    days_per_week: PositiveFloat | None = None


ExperienceScope = Literal["overall", "skill_specific"]
ExperienceDemand = Literal["required", "preferred", "ambiguous"]


class ExperienceObservation(JobEvidence):
    level: NonBlank | None = None
    minimum_years: float = Field(ge=0, allow_inf_nan=False)
    maximum_years: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    scope: ExperienceScope | None = None
    demand: ExperienceDemand | None = None


class Extraction(BaseModel):
    skills: list[Finding]
    pay: list[PayObservation]
    pay_disclosures: list[JobEvidence] = Field(default_factory=list)
    work_arrangements: list[Finding] = Field(default_factory=list)
    required_qualifications: list[Finding] = Field(default_factory=list)
    preferred_qualifications: list[Finding] = Field(default_factory=list)
    experience_requirements: list[ExperienceObservation] = Field(default_factory=list)
    search_keywords: NonBlank | None = None
    outlook: HiringOutlook | None = None
    batch_has_postings: bool = True
    failed_posting_ids: list[str] = Field(default_factory=list)
    reviewed_posting_ids: list[str] = Field(default_factory=list)
    excluded_postings: dict[str, str] = Field(default_factory=dict)


class EvidenceArguments(BaseModel):
    jobId: str
    quote: str


class SkillArguments(BaseModel):
    name: str
    sourceSkill: str
    quote: str


class QualificationArguments(BaseModel):
    name: str
    demand: Literal["required", "preferred"]
    quote: str


class WorkArrangementArguments(BaseModel):
    label: Literal["On-site", "Hybrid", "Remote", "Flexible"]
    quote: str


class ExperienceArguments(BaseModel):
    quote: str
    level: str | None
    minimum_years: float
    maximum_years: float | None
    scope: ExperienceScope
    demand: ExperienceDemand


class PayArguments(BaseModel):
    quote: str
    currency: str
    period: PayPeriod | None
    minimum: float | None
    maximum: float | None
    kind: PayKind
    hours_per_week: float | None
    days_per_week: float | None


class OutlookArguments(BaseModel):
    label: HiringOutlookLabel
    reason: str
    evidence: list[EvidenceArguments]


class HiringOutlookArguments(BaseModel):
    outlook: OutlookArguments
    job_description: str | None = None


class PostingResultArguments(BaseModel):
    jobId: str
    disposition: Literal["reviewed", "excluded"]
    exclusion_reason: str | None
    skills: list[SkillArguments]
    pay: list[PayArguments]
    pay_disclosures: list[str]
    work_arrangement: WorkArrangementArguments | None
    qualifications: list[QualificationArguments]
    experience: list[ExperienceArguments]


class ExtractionArguments(BaseModel):
    results: list[PostingResultArguments]
    outlook: OutlookArguments | None


@tool(args_schema=ExtractionArguments)
def record_evidence(results: list[PostingResultArguments], outlook: OutlookArguments | None) -> None:
    """Return one extraction result for each supplied job ID."""


class ScreeningExclusion(BaseModel):
    jobId: str
    reason: str


class ScreeningArguments(BaseModel):
    exclusions: list[ScreeningExclusion]


@tool(args_schema=ScreeningArguments)
def record_screening(exclusions: list[ScreeningExclusion]) -> None:
    """Exclude only obvious mismatches. Every other ad proceeds to full review."""


async def _screen_postings(model: BaseChatModel, batch: list[dict], context: dict) -> dict[str, str]:
    refs = {f"j{index}": job for index, job in enumerate(batch)}
    payload = {
        **{key: context[key] for key in ("role", "markets", "constraints")},
        "postings": [
            {"jobId": ref, "title": job["title"], "location": job.get("location")}
            for ref, job in refs.items()
        ],
    }
    try:
        await trace_event("screen.input", payload)
        messages = [("system", SCREENING_INSTRUCTIONS), ("human", _extraction_json(payload))]
        azure_response_headers.set({})
        bound, record = prepare_model_call(model, [record_screening], messages, reasoning_effort="minimal")
        decision = None
        try:
            decision = await bound.ainvoke(messages)
        finally:
            record(decision)
        await trace_event("screen.decision", decision)
        (call,) = decision.tool_calls
        if call["name"] != record_screening.name:
            return {}
        args = ScreeningArguments.model_validate(call["args"])
    except Exception as error:
        await trace_event("screen.error", error)
        return {}
    excluded = {
        refs[item.jobId]["id"]: item.reason.strip()
        for item in args.exclusions if item.jobId in refs and item.reason.strip()
    }
    await trace_event("screen.result", {"postingCount": len(batch), "excludedPostings": excluded})
    return excluded


@tool(args_schema=HiringOutlookArguments)
def record_hiring_outlook(outlook: OutlookArguments, job_description: str | None = None) -> None:
    """Submit the hiring outlook based on the reviewed postings."""


def _matches_source(evidence: JobEvidence, jobs: dict[str, dict]) -> bool:
    job = jobs.get(evidence.job_id)
    return bool(job and evidence.quote.strip() and any(
        evidence.quote in (job.get(field) or "") for field in ("title", "description")
    ))


def _valid_pay(observation: PayObservation, jobs: dict[str, dict]) -> bool:
    lower, upper = observation.minimum, observation.maximum
    bounds_ok = (
        (observation.kind == "maximum" and lower is None and upper is not None)
        or (observation.kind == "minimum" and lower is not None and upper is None)
        or (lower is not None and upper is not None and (
            (observation.kind == "range" and lower <= upper)
            or (observation.kind in {"fixed", "midpoint"} and lower == upper)
        ))
    )
    return (
        observation.job_id in jobs
        and not jobs[observation.job_id].get("salaryPredicted")
        and bounds_ok
        and re.fullmatch(r"[A-Za-z]{3}", observation.currency) is not None
    )


_RUPEE_AMOUNT = r"(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?"
_ADVERTISED_PAY_PREFIX = r"(?:base\s+)?(?:pay|salary)(?:\s+budget)?\s*:?\s*"
_INR_PAY_RANGE = re.compile(
    rf"{_ADVERTISED_PAY_PREFIX}(?:(?:₹|INR)\s*)(?P<minimum>{_RUPEE_AMOUNT})\s*"
    rf"(?:[-–—]|to)\s*(?:(?:₹|INR)\s*)?(?P<maximum>{_RUPEE_AMOUNT})\s*"
    r"(?:(?:a|per|/)\s*(?P<period>hour|day|week|month|year))?\.?\s*",
    re.IGNORECASE,
)
_LPA_PAY_RANGE = re.compile(
    rf"(?:{_ADVERTISED_PAY_PREFIX}|budget\s*:\s*)(?:₹\s*)?(?P<minimum>{_RUPEE_AMOUNT})(?:\s*LPA)?\s*"
    rf"(?:[-–—]|to)\s*(?:₹\s*)?(?P<maximum>{_RUPEE_AMOUNT})\s*LPA\.?\s*",
    re.IGNORECASE,
)
_RUPEES_PER_LAKH = 100_000
_INR_ONE_BOUND = re.compile(
    rf"{_ADVERTISED_PAY_PREFIX}(?P<bound>up\s+to|from|starting\s+at)\s*"
    rf"(?:(?:₹|INR)\s*)?(?P<amount>{_RUPEE_AMOUNT})\s*"
    r"(?:(?:a|per|/)\s*(?P<period>hour|day|week|month|year)|(?P<lpa>LPA))?\.?\s*",
    re.IGNORECASE,
)
_INR_SALARY_MIDPOINT = re.compile(
    r"(?:At [^.!?]+? we believe in pay transparency and have set the )?"
    r"midpoint of the salary band (?:for this role )?(?:at|is)\s+"
    rf"(?P<amount>{_RUPEE_AMOUNT})\s*INR\.?",
    re.IGNORECASE,
)


def _recover_explicit_pay(citation: JobEvidence, job: dict) -> PayObservation | None:
    quote = citation.quote.strip().replace("*", "")
    in_india = any(area == "IN" or area.endswith(", IN") for area in job.get("cohorts", []))
    match = _INR_PAY_RANGE.fullmatch(quote)
    multiplier = 1
    period = match["period"].lower() if match and match["period"] else None
    if not match and in_india:
        match = _LPA_PAY_RANGE.fullmatch(quote)
        multiplier = _RUPEES_PER_LAKH
        period = "year"
    if not match:
        if midpoint := _INR_SALARY_MIDPOINT.fullmatch(quote):
            value = float(midpoint["amount"].replace(",", ""))
            if 0 < value < float("inf"):
                return PayObservation(
                    jobId=citation.job_id, quote=citation.quote, currency="INR", period=None,
                    kind="midpoint", minimum=value, maximum=value,
                )
            return None
        bound = _INR_ONE_BOUND.fullmatch(quote)
        if not bound or not (in_india if bound["lpa"] else re.search(r"₹|\bINR\b", quote, re.IGNORECASE)):
            return None
        value = float(bound["amount"].replace(",", "")) * (_RUPEES_PER_LAKH if bound["lpa"] else 1)
        if not 0 < value < float("inf"):
            return None
        upper_only = " ".join(bound["bound"].casefold().split()) == "up to"
        period = "year" if bound["lpa"] else bound["period"]
        return PayObservation(
            jobId=citation.job_id, quote=citation.quote, currency="INR", period=period.lower() if period else None,
            kind="maximum" if upper_only else "minimum",
            minimum=None if upper_only else value, maximum=value if upper_only else None,
        )
    lower = float(match["minimum"].replace(",", "")) * multiplier
    upper = float(match["maximum"].replace(",", "")) * multiplier
    if 0 < lower <= upper < float("inf"):
        return PayObservation(jobId=citation.job_id, quote=citation.quote, currency="INR", period=period,
                              minimum=lower, maximum=upper)
    return None


def _annual_pay(observation: PayObservation) -> AnnualPayPoint | None:
    period_assumed = observation.period is None
    multiplier = {"year": 1, "month": 12, "week": 52}.get(observation.period or "year")
    estimated = period_assumed
    if observation.period == "hour":
        multiplier = 52 * (observation.hours_per_week or PAY_HOURS_PER_WEEK)
        estimated = observation.hours_per_week is None
    elif observation.period == "day":
        multiplier = 52 * (observation.days_per_week or PAY_DAYS_PER_WEEK)
        estimated = observation.days_per_week is None
    if multiplier is None:
        return None
    lower = observation.minimum * multiplier if observation.minimum is not None else None
    upper = observation.maximum * multiplier if observation.maximum is not None else None
    if any(value is not None and not isfinite(value) for value in (lower, upper)):
        return None
    return AnnualPayPoint(
        jobId=observation.job_id, quote=observation.quote,
        currency=observation.currency.upper(), kind=observation.kind,
        minimum=lower, maximum=upper, estimated=estimated,
        periodAssumed=True if period_assumed else None,
    )


def _employer_names(jobs: Iterable[dict]) -> set[str]:
    return {
        " ".join(company.casefold().split())
        for job in jobs
        if (company := job.get("company")) and company.strip()
    }


def _observed_demand(jobs: dict[str, dict]) -> ObservedDemand:
    employer_counts: Counter[str] = Counter()
    employer_labels: dict[str, str] = {}
    posted_dates = []
    for job in jobs.values():
        if company := " ".join((job.get("company") or "").split()):
            employer = company.casefold()
            employer_labels.setdefault(employer, company)
            employer_counts[employer] += 1
        if posted_at := job.get("created"):
            try:
                posted_dates.append(datetime.fromisoformat(posted_at).date())
            except ValueError:
                continue

    employers = sorted(employer_counts, key=lambda employer: (-employer_counts[employer], employer))
    return ObservedDemand(
        postingCount=len(jobs),
        employerCount=len(employers),
        topEmployers=[EmployerDemand(name=employer_labels[employer], postingCount=employer_counts[employer])
                      for employer in employers],
        datedPostingCount=len(posted_dates),
        unknownDateCount=len(jobs) - len(posted_dates),
        earliestPostedAt=min(posted_dates).isoformat() if posted_dates else None,
        latestPostedAt=max(posted_dates).isoformat() if posted_dates else None,
    )


def _confidence(job_ids: Iterable[str], jobs: dict[str, dict]) -> EvidenceConfidence:
    distinct_ids = set(job_ids)
    if len(distinct_ids) < MIN_REPEATED_EVIDENCE_POSTINGS:
        return "Low"
    if len(_employer_names(jobs[job_id] for job_id in distinct_ids)) >= MIN_CORROBORATING_EMPLOYERS:
        return "High"
    return "Medium"


def _supports_finding(label: str, evidence: JobEvidence, jobs: dict[str, dict], *, skill: bool) -> bool:
    if evidence.job_id not in jobs:
        return False
    if not skill:
        return True
    if evidence.source_skill is not None:
        return bool(re.search(rf"(?<!\w){re.escape(evidence.source_skill)}(?!\w)", evidence.quote))
    # Older checkpoints cited the visible label directly. Keep posting-linked
    # observations from that schema, including their unverified quotes.
    if not _matches_source(evidence, jobs):
        return True
    term = " ".join(label.casefold().split())
    quote = " ".join(evidence.quote.casefold().split())
    return bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", quote))


def _findings(findings: list[Finding], jobs: dict[str, dict], *, skills: bool = False) -> list[ReportFinding]:
    labels: dict[str, str] = {}
    evidence_by_label: dict[str, dict[str, JobEvidence]] = defaultdict(dict)
    for finding in findings:
        label = " ".join(finding.label.split()) if skills else finding.label
        key = " ".join(label.casefold().split())
        labels.setdefault(key, label)
        for evidence in finding.evidence:
            if evidence.job_id not in jobs:
                continue
            matches = _matches_source(evidence, jobs)
            previous = evidence_by_label[key].setdefault(evidence.job_id, evidence)
            if matches and not _matches_source(previous, jobs):
                evidence_by_label[key][evidence.job_id] = evidence
    result = []
    for key, evidence in evidence_by_label.items():
        verified_ids = [
            job_id for job_id, item in evidence.items()
            if _matches_source(item, jobs) and _supports_finding(labels[key], item, jobs, skill=skills)
        ]
        result.append(ReportFinding(
            label=labels[key],
            evidence=list(evidence.values()),
            postingCount=len(evidence),
            confidence=_confidence(verified_ids, jobs),
        ))
    return sorted(result, key=lambda finding: (-len(finding.evidence), finding.label.casefold()))


def _overall_experience(
    extractions: list[Extraction], reviewed: dict[str, dict],
) -> dict[str, ExperienceObservation]:
    by_posting: dict[str, dict[float, ExperienceObservation]] = defaultdict(dict)
    ambiguous_postings = set()
    for batch in extractions:
        for item in batch.experience_requirements:
            if item.scope != "overall" or item.job_id not in reviewed:
                continue
            if item.demand == "ambiguous":
                ambiguous_postings.add(item.job_id)
            elif item.demand == "required":
                by_posting[item.job_id].setdefault(item.minimum_years, item)
    return {
        job_id: next(iter(minima.values()))
        for job_id, minima in by_posting.items()
        if len(minima) == 1 and job_id not in ambiguous_postings
    }


def _experience_distribution(
    experience: dict[str, ExperienceObservation], reviewed_posting_count: int,
) -> ExperienceDistribution:
    evidence_by_minimum: dict[float, list[JobEvidence]] = defaultdict(list)
    for item in experience.values():
        evidence_by_minimum[item.minimum_years].append(JobEvidence(jobId=item.job_id, quote=item.quote))
    return ExperienceDistribution(
        reviewedPostingCount=reviewed_posting_count,
        postingCount=len(experience),
        medianMinimumYears=median([item.minimum_years for item in experience.values()]) if experience else None,
        groups=[
            ExperienceMinimumGroup(minimumYears=years, postingCount=len(evidence), evidence=evidence)
            for years, evidence in sorted(evidence_by_minimum.items())
        ],
    )


def _report_dimensions(
    extractions: list[Extraction], reviewed: dict[str, dict], experience: dict[str, ExperienceObservation],
) -> ReportDimensions:
    arrangements = _findings([item for batch in extractions for item in batch.work_arrangements], reviewed)
    category_counts = Counter(citation.job_id for finding in arrangements for citation in finding.evidence)
    for finding in arrangements:
        finding.evidence = [citation for citation in finding.evidence if category_counts[citation.job_id] == 1]
        finding.posting_count = len(finding.evidence)
    arrangements = [finding for finding in arrangements if finding.evidence]
    arrangements.sort(key=lambda finding: (-len(finding.evidence), finding.label))

    def qualifications(field: Literal["required_qualifications", "preferred_qualifications"]) -> dict[str, ReportFinding]:
        findings = [item for batch in extractions for item in getattr(batch, field)]
        return {" ".join(item.label.casefold().split()): item for item in _findings(findings, reviewed)}

    required = qualifications("required_qualifications")
    preferred = qualifications("preferred_qualifications")
    comparisons = []
    for key in required.keys() | preferred.keys():
        required_evidence = required[key].evidence if key in required else []
        preferred_evidence = preferred[key].evidence if key in preferred else []
        comparisons.append(QualificationComparison(
            label=(required.get(key) or preferred[key]).label,
            requiredPostingCount=len(required_evidence),
            preferredPostingCount=len(preferred_evidence),
            requiredEvidence=required_evidence,
            preferredEvidence=preferred_evidence,
        ))
    comparisons.sort(key=lambda row: (-row.required_posting_count, -row.preferred_posting_count, row.label.casefold()))
    by_level: dict[str, list[ExperienceObservation]] = defaultdict(list)
    for observation in experience.values():
        if observation.level:
            by_level[observation.level.casefold()].append(observation)
    level_summary = []
    for observations in by_level.values():
        years = [item.minimum_years for item in observations]
        level_summary.append(ExperienceByRoleLevel(
            level=observations[0].level, postingCount=len(years),
            minimumYears=min(years), medianYears=median(years), maximumYears=max(years),
            evidence=[JobEvidence(jobId=item.job_id, quote=item.quote) for item in observations],
        ))
    level_summary.sort(key=lambda item: (-item.posting_count, item.level.casefold()))
    return ReportDimensions(
        workArrangements=arrangements, qualifications=comparisons, experienceByRoleLevel=level_summary,
        experienceDistribution=_experience_distribution(experience, sum(
            job_id in experience or bool((job.get("description") or "").strip())
            for job_id, job in reviewed.items()
        )),
    )


def _salary(
    pay: list[PayObservation], disclosures: list[JobEvidence], jobs: dict[str, dict],
    *, failed_posting_ids: set[str] | None = None,
) -> SalaryBrief:
    observations = []
    disclosed = {
        item.job_id: item for item in disclosures
        if item.job_id in jobs and not jobs[item.job_id].get("salaryPredicted")
    }
    for observation in pay:
        if _valid_pay(observation, jobs):
            observations.append(observation)
            disclosed[observation.job_id] = JobEvidence(jobId=observation.job_id, quote=observation.quote)
    normalized_ids = {item.job_id for item in observations}
    for job_id, citation in disclosed.items():
        if job_id in normalized_ids:
            continue
        if observation := _recover_explicit_pay(citation, jobs[job_id]):
            observations.append(observation)
    known_ids = {item.job_id for item in observations}
    for job_id, job in jobs.items():
        if job_id in known_ids or job.get("salaryPredicted"):
            continue
        for quote in (job.get("description") or "").splitlines():
            if not quote.strip():
                continue
            source = JobEvidence(jobId=job_id, quote=quote)
            if observation := _recover_explicit_pay(source, job):
                observations.append(observation)
                disclosed.setdefault(job_id, source)

    annual, groups = _annual_pay_summary(observations, jobs)
    # Count ads with text the model could assess, including disclosures stated in a title.
    unreviewed = failed_posting_ids or set()
    reviewed = len(disclosed.keys() | {
        job_id for job_id, job in jobs.items()
        if job.get("description") and job_id not in unreviewed
    })
    return SalaryBrief(
        status="comparable" if groups else "insufficient",
        groups=groups,
        annualObservations=annual,
        disclosure=PayDisclosure(
            reviewedPostingCount=reviewed,
            disclosedPostingCount=len(disclosed),
            comparablePostingCount=len({item.job_id for group in groups for item in group.evidence}),
            rate=len(disclosed) / reviewed if reviewed else None,
            evidence=list(disclosed.values()),
        ),
    )


def _annual_pay_summary(
    observations: list[PayObservation], jobs: dict[str, dict] | None = None,
) -> tuple[list[AnnualPayPoint], list[SalaryGroup]]:
    by_posting: dict[tuple[str, str], list[AnnualPayPoint]] = defaultdict(list)
    for item in observations:
        if point := _annual_pay(item):
            by_posting[(point.currency, point.job_id)].append(point)
    annual = []
    for points in by_posting.values():
        complete = [point for point in points if point.kind in {"range", "fixed"}]
        candidates = complete or points
        if len({(point.kind, point.minimum, point.maximum) for point in candidates}) == 1:
            annual.append(candidates[0])
    return annual, _annual_pay_groups(annual, jobs)


def _annual_pay_groups(
    annual: list[AnnualPayPoint], jobs: dict[str, dict] | None = None,
) -> list[SalaryGroup]:
    by_currency: dict[str, list[AnnualPayPoint]] = defaultdict(list)
    for point in annual:
        if point.kind in {"range", "fixed"}:
            by_currency[point.currency].append(point)
    groups = []
    for currency, points in sorted(by_currency.items()):
        if len(points) < MIN_COMPARABLE_PAY_POSTINGS:
            continue
        lower = [item.minimum for item in points if item.minimum is not None]
        upper = [item.maximum for item in points if item.maximum is not None]
        groups.append(SalaryGroup(
            currency=currency, period="year", postingCount=len(points),
            minimum=min(lower), maximum=max(upper),
            evidence=[JobEvidence(jobId=item.job_id, quote=item.quote) for item in points],
            confidence=_confidence((item.job_id for item in points), jobs) if jobs is not None else None,
            lowerBoundDistribution=_distribution(lower),
            upperBoundDistribution=_distribution(upper),
        ))
    return groups


def _saved_annual_salary(salary: SalaryBrief, notes: RunNotes | None, *, legacy: bool) -> SalaryBrief:
    if salary.disclosure is None:
        return salary
    existing_postings = {point.job_id for point in salary.annual_observations}
    observations = []
    for citation in salary.disclosure.evidence:
        if citation.job_id in existing_postings:
            continue
        if item := _recover_explicit_pay(citation, {"cohorts": notes.markets if notes else []}):
            if legacy or item.period is None:
                observations.append(item)
    if not observations:
        return salary
    recovered, groups = _annual_pay_summary(observations)
    if not recovered:
        return salary
    annual = [*salary.annual_observations, *recovered]
    if not legacy:
        changed_currencies = {point.currency for point in recovered if point.kind in {"range", "fixed"}}
        if not changed_currencies:
            return salary.model_copy(update={"annual_observations": annual})
        groups = [group for group in salary.groups if group.currency not in changed_currencies]
        groups.extend(_annual_pay_groups([point for point in annual if point.currency in changed_currencies]))
        groups.sort(key=lambda group: group.currency)
    disclosure = salary.disclosure.model_copy(update={
        "comparable_posting_count": len({item.job_id for group in groups for item in group.evidence}),
    })
    return SalaryBrief(
        status="comparable" if groups else "insufficient",
        annualObservations=annual, groups=groups, disclosure=disclosure,
    )


def _distribution(values: Iterable[float]) -> SalaryDistribution:
    lower, median, upper = quantiles(values, method="inclusive")
    return SalaryDistribution(median=median, q1=lower, q3=upper)


def _failure_kind(error: Exception) -> str:
    code = getattr(error, "code", None)
    if not code and isinstance(error, ValueError):
        match = re.match(r"(?:ResponseError\(code=['\"])?([a-z][a-z0-9_]+)(?:['\"]|:)", str(error))
        code = match[1] if match else None
    status = getattr(error, "status_code", None) or 0
    if code in {"context_length_exceeded", "max_output_tokens"} or type(error).__name__ in {
        "ContextOverflowError", "OpenAIContextOverflowError", "OpenAIAPIContextOverflowError",
    }:
        return "context"
    if code in {"insufficient_quota", "billing_hard_limit_reached", "api_key_spend_limit_exceeded",
                "organization_usage_limit_exceeded", "project_spend_limit_exceeded", "credit_balance_exhausted"}:
        return "billing"
    if status in {401, 403, 404}:
        return "configuration"
    if status == 429 or code in {"rate_limit_exceeded", "rate_limit_error", "slow_down"}:
        return "rate"
    if isinstance(error, APIConnectionError) or status in {408, 409} or status >= 500 or code in {
        "server_error", "internal_error", "server_is_overloaded", "request_timeout", "connection_failed",
    }:
        return "transient"
    return "permanent"


async def _wait_for_retry(error: Exception | None, retries_used: int, *, rate_limited: bool = False) -> None:
    headers = getattr(getattr(error, "response", None), "headers", None) or azure_response_headers.get() or {}
    for name, divisor in (("retry-after-ms", 1000), ("retry-after", 1), ("x-ratelimit-reset-tokens", 1)):
        if name == "x-ratelimit-reset-tokens" and not rate_limited:
            continue
        with suppress(TypeError, ValueError):
            seconds = float(headers.get(name)) / divisor
            if 0 < seconds < float("inf"):
                await asyncio.sleep(seconds)
                return
    # Use the installed SDK's backoff bounds when the server gives no positive delay.
    await asyncio.sleep(min(INITIAL_RETRY_DELAY * 2 ** retries_used, MAX_RETRY_DELAY) * (1 - random() / 4))


def _resolve_citation(evidence: JobEvidence, batch: dict[str, dict]) -> bool:
    if evidence.job_id not in batch:
        return False
    evidence.job_id = batch[evidence.job_id]["id"]
    return True


def _verified_outlook(args: OutlookArguments | None, jobs: dict[str, dict]) -> HiringOutlook | None:
    if args is None or not args.reason.strip():
        return None
    evidence = {}
    for item in args.evidence:
        try:
            citation = JobEvidence.model_validate(item.model_dump())
        except ValidationError:
            continue
        if _matches_source(citation, jobs) and _resolve_citation(citation, jobs):
            evidence.setdefault(citation.job_id, citation)
    if args.label != "Insufficient evidence" and not evidence:
        return None
    reason = _clean_outlook_reason(args.reason)
    if not reason:
        return None
    return HiringOutlook(label=args.label, reason=reason, evidence=list(evidence.values()))


def _posting_skills(result: PostingResultArguments, job_id: str) -> list[Finding]:
    if result.disposition == "excluded":
        return []
    findings = []
    for skill in result.skills:
        with suppress(ValidationError):
            evidence = JobEvidence(jobId=job_id, quote=skill.quote, sourceSkill=skill.sourceSkill)
            findings.append(Finding(label=skill.name, evidence=[evidence]))
    return findings


def _verify_extraction(
    results: dict[str, PostingResultArguments], batch: dict[str, dict], outlook: OutlookArguments | None,
) -> Extraction:
    extraction = Extraction(skills=[], pay=[], batch_has_postings=False)
    accepted = {}
    for ref, row in results.items():
        job = batch[ref]
        job_id = job["id"]
        if row.disposition == "excluded":
            extraction.excluded_postings[job_id] = row.exclusion_reason or "The ad did not match the request."
            continue
        accepted[ref] = job
        extraction.reviewed_posting_ids.append(job_id)
        extraction.skills.extend(_posting_skills(row, job_id))
        for candidate in row.pay:
            with suppress(ValidationError):
                observation = PayObservation(jobId=job_id, **candidate.model_dump())
                if _valid_pay(observation, {job_id: job}):
                    extraction.pay.append(observation)
        for quote in row.pay_disclosures:
            with suppress(ValidationError):
                extraction.pay_disclosures.append(JobEvidence(jobId=job_id, quote=quote))
        for candidate in row.experience:
            with suppress(ValidationError):
                extraction.experience_requirements.append(ExperienceObservation(jobId=job_id, **candidate.model_dump()))
        if arrangement := row.work_arrangement:
            with suppress(ValidationError):
                evidence = JobEvidence(jobId=job_id, quote=arrangement.quote)
                extraction.work_arrangements.append(Finding(label=arrangement.label, evidence=[evidence]))
        for qualification in row.qualifications:
            with suppress(ValidationError):
                evidence = JobEvidence(jobId=job_id, quote=qualification.quote)
                findings = (extraction.required_qualifications if qualification.demand == "required"
                            else extraction.preferred_qualifications)
                findings.append(Finding(label=qualification.name, evidence=[evidence]))
    extraction.batch_has_postings = bool(accepted)
    extraction.outlook = _verified_outlook(outlook, accepted)
    return extraction


def _covered_rows(
    rows: list[PostingResultArguments], batch: dict[str, dict], *, partial_description: bool,
) -> tuple[dict[str, PostingResultArguments], dict]:
    accepted: dict[str, PostingResultArguments] = {}
    ambiguous = set()
    duplicates = set()
    unknown = set()
    for row in rows:
        ref = row.jobId
        if ref not in batch:
            unknown.add(ref)
        elif partial_description and row.disposition == "excluded":
            ambiguous.add(ref)
        elif (prior := accepted.get(ref)) is not None:
            duplicates.add(ref)
            if prior != row:
                ambiguous.add(ref)
        else:
            accepted[ref] = row
    for ref in ambiguous:
        accepted.pop(ref, None)
    return accepted, {
        "duplicateRefs": sorted(duplicates),
        "unknownRefs": sorted(unknown),
        "ambiguousRefs": sorted(ambiguous),
    }


def _split_description(description: str) -> tuple[str, str] | None:
    if len(description) < 2:
        return None
    midpoint = len(description) // 2
    for separator in (r"\n\s*\n", r"\n", r"\s"):
        boundary = min(
            (match.end() for match in re.finditer(separator, description) if match.end() < len(description)),
            key=lambda index: abs(index - midpoint),
            default=None,
        )
        if boundary is not None:
            midpoint = boundary
            break
    return description[:midpoint], description[midpoint:]


async def _stream_extraction(bound, messages, on_item: Callable[[object], None]):
    items = ijson.sendable_list()
    parser = ijson.items_coro(items, "results.item")
    decision = None
    parsing = True
    try:
        async for chunk in bound.astream(messages):
            decision = chunk if decision is None else decision + chunk
            if not parsing or not isinstance(chunk, AIMessageChunk):
                continue
            for call in chunk.tool_call_chunks:
                if fragment := call.get("args"):
                    try:
                        parser.send(fragment.encode("utf-8"))
                    except ijson.JSONError:
                        parsing = False
                    for item in items:
                        on_item(item)
                    items.clear()
    finally:
        with suppress(ijson.JSONError):
            parser.close()
    if decision is None:
        raise AnalysisError("The extraction stream ended without a response.")
    await trace_event("azure.stream.completed", {
        "usage": decision.usage_metadata, "metadata": decision.response_metadata,
    })
    return decision


def _extraction_payload(batch: dict[str, dict], context: dict, *, partial_description: bool = False) -> dict:
    return {
        "postings": [
            {"jobId": ref, **{key: job[key] for key in (
                "title", "location", "description", "cohorts", "advertisedPay", "advertisedExperience",
            ) if key in job}}
            for ref, job in batch.items()
        ],
        "role": context["role"],
        "markets": context["markets"],
        "constraints": context["constraints"],
        **({"known_skills": context["known_skills"]} if context.get("known_skills") else {}),
        "partial_description": partial_description,
        "batch_covers_sample": not partial_description and len(batch) == context["retrieved_posting_count"],
    }


def _extraction_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


@dataclass
class TokenBatch:
    tokenizer: tiktoken.Encoding
    limit: int
    fixed_tokens: int

    @classmethod
    def for_model(cls, model: BaseChatModel, rate_limit: int | None = None) -> "TokenBatch":
        model_name = getattr(model, "model_name", "")
        try:
            limit = analysis_input_token_limit(model_name)
        except ValueError as error:
            raise AnalysisError(str(error)) from error
        if rate_limit:
            limit = min(limit, rate_limit)
        try:
            tokenizer = tiktoken.encoding_for_model(model_name)
        except KeyError:
            tokenizer = tiktoken.get_encoding("o200k_base")
        schema = _extraction_json(convert_to_openai_tool(record_evidence, strict=True))
        fixed = len(tokenizer.encode_ordinary(EXTRACTION_INSTRUCTIONS)) + len(tokenizer.encode_ordinary(schema))
        return cls(tokenizer, limit, fixed)

    def estimate(self, serialized: str) -> int:
        return self.fixed_tokens + len(self.tokenizer.encode_ordinary(serialized))

    def size(self, items: list[dict], context: dict) -> int:
        payload = _extraction_payload({f"j{index}": job for index, job in enumerate(items)}, context)
        return self.estimate(_extraction_json(payload))

    def next_batch(self, jobs: list[dict], offset: int, context: dict) -> list[dict]:
        # Find the largest consecutive group that fits. Oversized ads are split by the caller.
        low, high = 1, len(jobs) - offset
        while low < high:
            middle = (low + high + 1) // 2
            if self.size(jobs[offset:offset + middle], context) <= self.limit:
                low = middle
            else:
                high = middle - 1
        return jobs[offset:offset + low]

    def split_at(self, jobs: list[dict], context: dict, *, parts: int = 2) -> int:
        overhead = self.size([], context)
        target = overhead + (self.size(jobs, context) - overhead) // parts
        low, high = 1, len(jobs) - parts + 1
        while low < high:
            middle = (low + high) // 2
            if self.size(jobs[:middle], context) < target:
                low = middle + 1
            else:
                high = middle
        return low


async def _incomplete_extraction(batch: dict[str, dict], context: dict, reason: str) -> Extraction:
    missing = [job["id"] for job in batch.values()]
    await trace_event("analysis.incomplete", {"postingIds": missing, "reason": reason})
    return Extraction(
        skills=[], pay=[], batch_has_postings=False, failed_posting_ids=missing, search_keywords=context["keywords"],
    )


async def _extract_available(
    model: BaseChatModel, jobs: list[dict], context: dict, *, token_batch: TokenBatch,
    partial_description: bool = False, on_skills: Callable[[list[Finding]], None] | None = None,
    on_excluded: Callable[[dict[str, str]], None] | None = None, quota_retries: int = 0,
    output_allowance: int | None = None,
) -> list[Extraction]:
    pending = {f"j{index}": job for index, job in enumerate(jobs)}
    completed = []

    async def split(reason: str) -> list[Extraction]:
        remaining = list(pending.values())
        await trace_event("analysis.retry_smaller", {"reason": reason, "postingCount": len(remaining)})
        if len(remaining) == 1:
            job = remaining[0]
            sections = _split_description(job.get("description") or "")
            if sections is None:
                return [*completed, await _incomplete_extraction(pending, context, reason)]
            batches = [[{**job, "description": section}] for section in sections]
            is_partial = True
        else:
            midpoint = token_batch.split_at(remaining, context)
            batches = [remaining[:midpoint], remaining[midpoint:]]
            token_batch.limit = min(token_batch.limit, max(token_batch.size(batch, context) for batch in batches))
            is_partial = partial_description
        for batch in batches:
            completed.extend(await _extract_available(
                model, batch, context, token_batch=token_batch, partial_description=is_partial,
                on_skills=on_skills, on_excluded=on_excluded, quota_retries=quota_retries,
                output_allowance=output_allowance,
            ))
        return completed

    streamed_rows: list[PostingResultArguments] = []

    def publish_item(item: object) -> None:
        with suppress(ValidationError):
            row = PostingResultArguments.model_validate(item)
            streamed_rows.append(row)
            if on_skills is not None and row.jobId in pending:
                on_skills(_posting_skills(row, pending[row.jobId]["id"]))

    async def reconcile(
        rows: list[PostingResultArguments], *, outlook: OutlookArguments | None = None, partial_response: bool = False,
    ) -> None:
        nonlocal pending
        covered, diagnostics = _covered_rows(rows, pending, partial_description=partial_description)
        missing = {ref: job for ref, job in pending.items() if ref not in covered}
        result = _verify_extraction(covered, pending, outlook if not missing else None)
        result.search_keywords = context["keywords"]
        await trace_event("analysis.coverage", {
            **diagnostics,
            "partialResponse": partial_response,
            "requestedPostingIds": [job["id"] for job in pending.values()],
            "reviewedPostingIds": result.reviewed_posting_ids,
            "excludedPostingIds": list(result.excluded_postings),
            "missingPostingIds": [job["id"] for job in missing.values()],
            "noEvidencePostingIds": [
                pending[ref]["id"] for ref, row in covered.items() if row.disposition == "reviewed" and not any((
                    row.skills, row.pay, row.pay_disclosures, row.work_arrangement, row.qualifications, row.experience,
                ))
            ],
        })
        if covered:
            if result.excluded_postings and on_excluded is not None:
                on_excluded(result.excluded_postings)
            await trace_event("tool.result", result)
            if on_skills is not None:
                on_skills(result.skills)
            completed.append(result)
        pending = missing

    failure = "The model did not return a usable result for every posting."
    for attempt in range(MAX_MODEL_RETRIES + 1):
        if not await continue_retrieval():
            return [*completed, await _incomplete_extraction(pending, context, "run finished early")]
        payload = _extraction_payload(pending, context, partial_description=partial_description)
        serialized = _extraction_json(payload)
        estimated_tokens = token_batch.estimate(serialized)
        if estimated_tokens > token_batch.limit:
            # A tiny description cannot be split to make an overlong fixed prompt fit.
            if len(pending) == 1:
                empty_job = {**next(iter(pending.values())), "description": ""}
                empty_payload = _extraction_payload({"j0": empty_job}, context, partial_description=True)
                if token_batch.estimate(_extraction_json(empty_payload)) >= token_batch.limit:
                    return [*completed, await _incomplete_extraction(pending, context, "fixed input exceeds token budget")]
            return await split("local token budget")

        messages = [("system", EXTRACTION_INSTRUCTIONS), ("human", serialized)]
        try:
            bound, record = prepare_model_call(
                model, [record_evidence], messages, estimated_input=estimated_tokens, reasoning_effort="low",
                output_allowance=output_allowance,
            )
        except ModelBudgetExhausted as error:
            return [*completed, await _incomplete_extraction(pending, context, str(error))]
        try:
            await trace_event("analysis.input", payload)
            await trace_event("analysis.token_budget", {
                "estimatedInputTokens": estimated_tokens, "inputLimit": token_batch.limit, "postingCount": len(pending),
            })
        except BaseException:
            record(rejected=True)
            raise
        azure_response_headers.set({})
        streamed_rows.clear()
        try:
            try:
                decision = (await _stream_extraction(bound, messages, publish_item) if on_skills is not None
                            else await bound.ainvoke(messages))
            except BaseException as error:
                status = getattr(error, "status_code", None)
                record(rejected=isinstance(status, int) and 400 <= status < 500)
                raise
            else:
                record(decision)
        except Exception as error:
            kind = _failure_kind(error)
            await trace_event("analysis.error", {"kind": kind, "postings": len(pending), "error": error})
            if kind in {"configuration", "billing"}:
                raise AnalysisUnavailable("Azure rejected the model configuration or billing quota.") from error
            if kind == "context":
                return await split(kind)
            if kind == "rate" and quota_retries < MAX_MODEL_RETRIES:
                quota = (azure_response_headers.get() or {}).get("x-ratelimit-limit-tokens", "")
                if quota.isdecimal() and int(quota) > 0:
                    token_batch.limit = min(token_batch.limit, int(quota))
                await _wait_for_retry(error, quota_retries, rate_limited=True)
                quota_retries += 1
                if len(pending) > 1:
                    return await split(kind)
                if attempt < MAX_MODEL_RETRIES:
                    continue
            if (kind == "transient" or isinstance(error, AnalysisError)) and attempt < MAX_MODEL_RETRIES:
                await _wait_for_retry(error, attempt)
                continue
            failure = f"Model request failed ({kind})."
            break

        await trace_event("agent.decision", decision)
        response = decision.response_metadata
        incomplete = response.get("incomplete_details") or {}
        reasons = {response.get("finish_reason"), response.get("normalized_finish_reason"), incomplete.get("reason")}
        refusal = isinstance(decision.content, list) and any(
            isinstance(block, dict) and block.get("type") == "refusal" for block in decision.content
        )
        if refusal or reasons & {"content_filter", "refusal"}:
            failure = "The model filtered or refused this extraction."
            break
        if reasons & {"length", "max_output_tokens", "context_length_exceeded"}:
            before = len(pending)
            if streamed_rows:
                await reconcile(streamed_rows, partial_response=True)
            if not pending:
                return completed
            if len(pending) < before:
                continue
            return await split("incomplete response")

        try:
            (call,) = decision.tool_calls
            if call["name"] != record_evidence.name:
                raise ValueError("Unexpected analysis tool")
            await trace_event("tool.call", call)
            if isinstance(decision, AIMessageChunk):
                (arguments,) = decision.tool_call_chunks
                args = ExtractionArguments.model_validate_json(arguments["args"])
            else:
                args = ExtractionArguments.model_validate(call["args"])
        except (AttributeError, KeyError, TypeError, ValidationError, ValueError) as error:
            await trace_event("analysis.error", error)
            if streamed_rows:
                await reconcile(streamed_rows, partial_response=True)
            if not pending:
                return completed
            continue

        await reconcile(args.results, outlook=args.outlook if payload["batch_covers_sample"] else None)
        if not pending:
            return completed

    return [*completed, await _incomplete_extraction(pending, context, failure)]


def _combined_findings(
    context: dict, skills: list[ReportFinding], salary: SalaryBrief, jobs: dict[str, dict],
    experience_by_job: dict[str, ExperienceObservation], *, role: str, retrieved_count: int,
) -> dict:
    skill_signals = []
    leading_skills = {finding.label for finding in _leading_findings(skills)}
    for finding in skills:
        example = next((item for item in finding.evidence if _matches_source(item, jobs)), None) if finding.label in leading_skills else None
        skill_signals.append({
            "label": finding.label,
            "postingCount": len(finding.evidence),
            **({"example": example.model_dump()} if example else {}),
        })

    pay_by_currency: dict[str, list[AnnualPayPoint]] = defaultdict(list)
    for point in salary.annual_observations:
        pay_by_currency[point.currency].append(point)
    annual_pay = []
    for currency, points in sorted(pay_by_currency.items()):
        complete = [point for point in points if point.kind in {"range", "fixed"}]
        lower = [point.minimum for point in complete if point.minimum is not None]
        upper = [point.maximum for point in complete if point.maximum is not None]
        example = next((point for point in complete + points if _matches_source(point, jobs)), None)
        annual_pay.append({
            "currency": currency,
            "period": "year",
            "annualizedPostingCount": len(points),
            "completePostingCount": len(complete),
            "averageLower": mean(lower) if lower else None,
            "averageUpper": mean(upper) if upper else None,
            "medianLower": median(lower) if lower else None,
            "medianUpper": median(upper) if upper else None,
            "example": JobEvidence(jobId=example.job_id, quote=example.quote).model_dump() if example else None,
        })

    years = [item.minimum_years for item in experience_by_job.values()]
    example_experience = next(iter(experience_by_job.values()), None)
    return {
        "role": role,
        "current_keywords": context["keywords"],
        "markets": context["markets"],
        "constraints": context["constraints"],
        "retrieved_posting_count": retrieved_count,
        "reviewed_posting_count": len(jobs),
        "employer_count": len(_employer_names(jobs.values())),
        "search_plan": context.get("search_plan"),
        "skills": skill_signals,
        "pay": {
            "disclosedPostingCount": salary.disclosure.disclosed_posting_count if salary.disclosure else 0,
            "annualByCurrency": annual_pay,
        },
        "experience": {
            "postingCount": len(years),
            "averageMinimumYears": mean(years) if years else None,
            "medianMinimumYears": median(years) if years else None,
            "example": JobEvidence(jobId=example_experience.job_id, quote=example_experience.quote).model_dump()
            if example_experience else None,
        },
    }


async def _assess_outlook(
    model: BaseChatModel, payload: dict, jobs: dict[str, dict],
) -> tuple[HiringOutlook | None, str | None]:
    if not (
        payload["skills"] or payload["pay"]["disclosedPostingCount"] or payload["experience"]["postingCount"]
    ):
        return None, None
    model = without_transport_retries(model)
    for attempt in range(MAX_MODEL_RETRIES + 1):
        await trace_event("outlook.input", payload)
        messages = [("system", OUTLOOK_INSTRUCTIONS), ("human", json.dumps(payload, ensure_ascii=False))]
        azure_response_headers.set({})
        try:
            bound, record = prepare_model_call(
                model, [record_hiring_outlook], messages, reasoning_effort="low", final_pass=True,
            )
            decision = None
            try:
                decision = await bound.ainvoke(messages)
            finally:
                record(decision)
        except Exception as error:
            await trace_event("outlook.error", {"attempt": attempt, "error": error})
            kind = _failure_kind(error)
            if kind not in {"rate", "transient", "context"} or attempt == MAX_MODEL_RETRIES:
                break
            if kind in {"rate", "context"} and len(payload["skills"]) > 1:
                payload = {**payload, "skills": payload["skills"][::2]}
            elif kind == "context":
                break
            if kind != "context":
                await _wait_for_retry(error, attempt, rate_limited=kind == "rate")
            continue
        try:
            await trace_event("outlook.decision", decision)
            if decision.response_metadata.get("normalized_finish_reason") in {"refusal", "content_filter"}:
                break
            (call,) = decision.tool_calls
            if call["name"] != record_hiring_outlook.name:
                raise ValueError("Unexpected hiring outlook tool")
            args = HiringOutlookArguments.model_validate(call["args"])
            signals = [*payload["skills"], *payload["pay"]["annualByCurrency"], payload["experience"]]
            supplied = {(example["jobId"], example["quote"]) for item in signals if (example := item.get("example"))}
            args.outlook.evidence = [item for item in args.outlook.evidence if (item.jobId, item.quote) in supplied]
            outlook = _verified_outlook(args.outlook, jobs)
            draft = (args.job_description or "").strip() or None
            if outlook is None and draft is None:
                raise ValueError("Final pass lacked a usable result")
        except (AttributeError, KeyError, ValidationError, ValueError) as error:
            await trace_event("outlook.error", {"attempt": attempt, "error": error})
            continue
        await trace_event("outlook.result", {"outlook": outlook, "jobDescription": draft})
        return outlook, draft
    raise AnalysisError("The hiring outlook could not be assessed.")


def _markdown_text(value: str) -> str:
    return re.sub(r"([\\\u0060*_#\[\]])", r"\\\1", escape(value, quote=False))


def _postings(count: int) -> str:
    return f"{count} {'posting' if count == 1 else 'postings'}"


def _readable_pay(amount: float, currency: str) -> str:
    if currency == "INR":
        if amount >= _RUPEES_PER_LAKH:
            lakhs = f"{amount / _RUPEES_PER_LAKH:,.2f}".rstrip("0").rstrip(".")
            return f"₹{lakhs} lakh"
        return f"₹{amount:,.0f}"
    return f"{currency} {amount:,.0f}"


def _pay_band(group: SalaryGroup) -> str:
    minimum = int(group.minimum) if group.minimum.is_integer() else group.minimum
    maximum = int(group.maximum) if group.maximum.is_integer() else group.maximum
    return f"{group.currency} {minimum:,} to {maximum:,} per {group.period}"


def _distribution_text(label: str, distribution: SalaryDistribution) -> str:
    return (
        f"{label} median {distribution.median:,.2f}. "
        f"Middle 50% {distribution.q1:,.2f} to {distribution.q3:,.2f}."
    )


def _leading_findings(findings: list[ReportFinding]) -> list[ReportFinding]:
    highest = max((len(finding.evidence) for finding in findings), default=0)
    return [finding for finding in findings if len(finding.evidence) == highest]


def _recommendations(jobs: dict[str, dict], skills: list[ReportFinding], salary: SalaryBrief) -> Recommendations:
    posted_titles = [
        Finding(label=job["title"], evidence=[JobEvidence(jobId=job_id, quote=job["title"])])
        for job_id, job in jobs.items()
    ]
    return Recommendations(
        titles=_leading_findings(_findings(posted_titles, jobs)),
        payBands=salary.groups,
        topSkills=_leading_findings(skills),
    )


def _run_notes(state: RetrievalState) -> RunNotes:
    outcome = state.get("outcome", {})
    has_more = outcome.get("hasMore", False)
    assumptions = [
        "Duplicate source rows are merged before analysis. Each retained posting counts once.",
        "The count covers the retrieved sample from the job sources.",
        "Employer counts use names as advertised, with differences in capitalisation and spacing combined.",
        "Posting dates use provider-reported dates. Google Jobs relative ages are estimated from the search snapshot. Missing or ambiguous dates are listed as unknown.",
        "Finding confidence reflects citation support. High findings have verified citations from multiple named employers. "
        "Medium findings recur across postings without multiple named employers. Low findings have at most one exact citation.",
        "A posting can appear in the search for a nearby area or a remote role. The searched areas describe the query scope.",
        "Skill and hiring-pattern counts include posting-linked observations. Only matched text contributes to finding confidence.",
        "Pay bands use comparable advertised base pay in the same currency and pay period.",
        "Median and middle 50% use the postings' lower and upper pay bounds separately, with sample quartiles.",
    ]
    if broader_queries := state.get("tried_queries", [])[1:]:
        assumptions.append("Broader title queries tried: " + ", ".join(broader_queries) + ".")
    counts = state.get("source_attempts") or {
        source: item.get("attempts", 0) for source, item in state.get("provider_progress", {}).items()
    }
    if counts:
        attempts = [
            f"{source}: {count} "
            f"{'market/query passes' if source == 'Employer feeds' else 'request attempts'}"
            for source, count in counts.items()
        ]
        assumptions.append("Source activity for this run: " + ", ".join(attempts) + ".")
    plan = SearchPlan.model_validate(state["search_plan"]) if "search_plan" in state else None
    return RunNotes(
        postingCount=len(state["jobs"]),
        morePagesAvailable=has_more,
        keywords=state["search_keywords"],
        markets=[cohort["label"] for cohort in state["cohorts"] if cohort.get("searched", True)],
        clarifications=[ClarificationRecord(**item) for item in state.get("history", [])],
        assumptions=assumptions,
        searchPlan=plan,
        datedPostingsInWindow=plan.dated_postings_in_window(state["jobs"]) if plan else None,
    )


def display_role(role: str) -> str:
    title = re.split(r"\s+OR\s+", role.lstrip("("), maxsplit=1, flags=re.IGNORECASE)[0].strip(' "“”')
    if title.islower():
        title = title.title()
        title = re.sub(r"\b(?:Ai|Ml|Llm|Nlp|Ui|Ux|Sql)\b", lambda match: match[0].upper(), title)
    return title


def _summary(role: str, notes: RunNotes, *, reviewed_count: int | None = None) -> str:
    scope = ", ".join(country_name(market) for market in notes.markets)
    where = f" in {scope}" if scope else ""
    if reviewed_count is not None and reviewed_count != notes.posting_count:
        return f"We reviewed {reviewed_count} of {_postings(notes.posting_count)} found for {display_role(role)} roles{where}."
    return f"We reviewed {_postings(notes.posting_count)} for {display_role(role)} roles{where}."


def _market_perspective(brief: AnalysisBrief, role: str) -> str:
    sentences = []
    leaders = _leading_findings(brief.skills)
    if leaders:
        names = ", ".join(item.label for item in leaders)
        count = _postings(len(leaders[0].evidence))
        if len(leaders) == 1:
            sentences.append(f"{names} was the most frequently cited skill, appearing in {count}.")
        else:
            sentences.append(f"The leading skills were {names}, each cited in {count}.")
        sentences.append("Lead the ad with the outcome the hire will own and name which of these skills they need on day one.")
    titles = brief.recommendations.titles if brief.recommendations else []
    if len(titles) == 1 and len(titles[0].evidence) > 1:
        title = titles[0]
        if title.label.casefold() != display_role(role).casefold():
            sentences.append(f"{title.label} appeared in {_postings(len(title.evidence))}. Use that title if it better reflects the scope of the role.")
    if not sentences:
        return "State the work the hire will own, then list the qualifications that are essential to delivering it."
    return " ".join(sentences)


def _consultant_brief(brief: AnalysisBrief, role: str, notes: RunNotes | None) -> ConsultantBrief:
    title = display_role(role) or "the requested role"
    markets = ", ".join(country_name(market) for market in notes.markets) if notes else ""
    scope = f" in {markets}." if markets else "."
    reviewed = brief.reviewed_posting_count
    if reviewed is not None and reviewed != brief.posting_count:
        market_read = [f"We found {_postings(brief.posting_count)} for {title}{scope} "
                       f"Analysis completed for {_postings(reviewed)}."]
    else:
        market_read = [f"We reviewed {_postings(brief.posting_count)} for {title}{scope}"]
    if demand := brief.observed_demand:
        if demand.employer_count:
            market_read.append(f"The ads name {demand.employer_count} distinct employers.")
        if leaders := demand.top_employers:
            largest = leaders[0].posting_count
            if largest > 1:
                lead_names = [employer.name for employer in leaders if employer.posting_count == largest]
                each = " each" if len(lead_names) > 1 else ""
                market_read.append(f"{', '.join(lead_names)} led with {largest} ads{each}.")
            elif demand.employer_count > 1:
                market_read.append("The ads are spread across employers, with one posting per named employer.")
        if demand.earliest_posted_at and demand.latest_posted_at:
            market_read.append(
                f"The dated ads run from {demand.earliest_posted_at} to {demand.latest_posted_at}."
                if demand.earliest_posted_at != demand.latest_posted_at
                else f"The dated ads are from {demand.latest_posted_at}."
            )
        if demand.unknown_date_count:
            market_read.append(f"{_postings(demand.unknown_date_count).capitalize()} did not show a date.")

    role_positioning = [f"Use {title} as the working ad title."]
    if brief.recommendations and len(brief.recommendations.titles) == 1:
        observed_title = brief.recommendations.titles[0]
        if len(observed_title.evidence) > 1 and observed_title.label.casefold() != title.casefold():
            role_positioning.append(
                f"{observed_title.label} appeared in {_postings(len(observed_title.evidence))}. "
                "Consider it if it describes the responsibilities and seniority more precisely."
            )
    skills = _leading_findings(brief.skills)
    if skills:
        skill_names = ", ".join(skill.label for skill in skills)
        mentions = _postings(len(skills[0].evidence))
        requirements = (
            f"Lead with {skill_names}. "
            + (f"Each appeared in {mentions}. " if len(skills) > 1 else f"It appeared in {mentions}. ")
            + "Put a skill under required qualifications when the hire needs it on day one. "
            "Use preferred qualifications for skills the team can teach after hiring."
        )
        supporting_jobs = [
            (skill.label, {citation.job_id for citation in skill.evidence})
            for skill in brief.skills
        ]
        most_common_pair = max(
            ((len(left_jobs & right_jobs), left, right)
             for (left, left_jobs), (right, right_jobs) in combinations(supporting_jobs, 2)),
            default=(0, "", ""),
        )
        count, first_skill, second_skill = most_common_pair
        if count > 1:
            requirements += (
                f" {first_skill} and {second_skill} appeared together in {_postings(count)}. "
                "If the job uses them together, ask candidates for one example that demonstrates both skills."
            )
        role_positioning.append(
            f"Suggested opening: “We’re hiring for a {title} role. Tell us how you’ve applied skills such as "
            f"{skill_names} to work you can walk us through.”"
        )
    else:
        requirements = "Confirm the skills this hire will use on day one before writing the qualifications."

    compensation = []
    annual_groups = [group for group in brief.salary.groups if group.period == "year"]
    if len(annual_groups) == 1:
        group = annual_groups[0]
        lower, upper = group.lower_bound_distribution, group.upper_bound_distribution
        if lower and upper:
            low, high = (_readable_pay(value, group.currency) for value in (lower.median, upper.median))
            compensation.append(
                f"Use {low}–{high} per year as a starting point for the pay discussion. "
                f"That is the typical advertised band across {group.posting_count} ads with complete amounts. "
                "Check the band against the seniority and location before publishing."
            )
        else:
            compensation.append("Check the observed range against the approved hiring budget before publishing.")
    elif annual_groups:
        compensation.append("Use the advertised ranges in the role’s currency to check the approved annual budget.")
    else:
        compensation.append(
            "There is no comparable advertised pay band. Publish the approved base-pay range in the role’s "
            "currency and state the pay period. If the budget is still open, get a benchmark for this "
            "seniority and location before setting the range."
        )

    publication_plan = (
        "Put the work arrangement and eligible locations in the ad. State any office attendance or travel "
        "requirements up front so applicants can decide whether the role works for them."
    )
    return ConsultantBrief(
        marketRead=" ".join(market_read),
        rolePositioning=" ".join(role_positioning),
        requirements=requirements,
        compensation=" ".join(compensation),
        publicationPlan=publication_plan,
        clientDecisions="Approve the title and the first responsibilities the ad should lead with. "
        "Agree which skills are required, where the hire can work and which pay band can be published.",
    )


def _consultant_markdown(report: ConsultantBrief) -> list[str]:
    sections = []
    for title, content in (
        ("Market activity", report.market_read),
        ("How to position the role", report.role_positioning),
        ("Qualifications", report.requirements),
        ("Compensation", report.compensation),
        ("Publication plan", report.publication_plan),
        ("Decisions before posting", report.client_decisions),
    ):
        sections.extend((f"## {title}", _markdown_text(content)))
    return sections


def _job_description(brief: AnalysisBrief, role: str, work_arrangement: str | None = None) -> str:
    title = display_role(role) or "Job title"
    markets = brief.run_notes.markets if brief.run_notes else []
    location = ", ".join(country_name(market) for market in markets)
    location = f"[Confirm hiring location within {location}]" if location else "[City or eligible remote locations]"
    arrangement = work_arrangement or "[Remote, hybrid, or on-site]"
    qualifications = brief.report_dimensions.qualifications if brief.report_dimensions else []
    strongest_required = max((item.required_posting_count for item in qualifications), default=0)
    required = list(dict.fromkeys(
        item.label for item in qualifications
        if strongest_required >= MIN_REPEATED_EVIDENCE_POSTINGS and item.required_posting_count == strongest_required
    ))
    required_keys = {label.casefold() for label in required}
    preferred_options = [item for item in qualifications if item.label.casefold() not in required_keys]
    strongest_preferred = max((item.preferred_posting_count for item in preferred_options), default=0)
    preferred = [
        item.label for item in preferred_options
        if strongest_preferred >= MIN_REPEATED_EVIDENCE_POSTINGS and item.preferred_posting_count == strongest_preferred
    ]
    lead_skills = [item.label for item in _leading_findings(brief.skills)]
    if not preferred:
        excluded = required_keys | {label.casefold() for label in lead_skills}
        alternatives = [item for item in brief.skills if item.label.casefold() not in excluded]
        preferred = [item.label for item in _leading_findings(alternatives)]

    opening = f"Join [team name] as a {title}. You’ll help deliver [what this hire will do and who it serves]."
    responsibilities = ["- Set the approach for your work, agree how success will be measured, and deliver it with the teams involved."]
    if lead_skills:
        examples = ", ".join(lead_skills)
        responsibilities.append(f"- Use {examples} to deliver [the main project or workflow for this hire].")
    responsibilities.append("- Share decisions and results with the people who depend on the work. Use their feedback to improve it.")

    sections = [
        title,
        "\n".join((
            "Company: [Company name]",
            f"Location: {location}",
            f"Work arrangement: {arrangement}",
            "Base pay: [Approved range, currency, and pay period]",
        )),
        "About the role",
        opening,
        "What you’ll do",
        "\n".join(responsibilities),
        "What you’ll need",
        "\n".join(f"- {label}." for label in required) if required else
        "- Experience delivering work relevant to this role. [Confirm the minimum skills and experience.]",
    ]
    if preferred:
        sections.extend(("Nice to have", "\n".join(f"- {label}." for label in preferred)))
    sections.extend((
        "How to apply",
        "Apply at [application link] and share an example of relevant work. Tell us what you owned and what you delivered.",
    ))
    return "\n\n".join(sections)


def _experience_markdown(distribution: ExperienceDistribution) -> list[str]:
    lines = [
        "### Advertised experience",
        f"{distribution.posting_count} of {_postings(distribution.reviewed_posting_count)} "
        "stated a minimum for overall required experience.",
    ]
    if distribution.median_minimum_years is not None:
        lines.append(f"The median advertised minimum was {distribution.median_minimum_years:g} years.")
        lines.extend(
            f"- {group.minimum_years:g} years minimum in {_postings(group.posting_count)}."
            for group in distribution.groups
        )
    return lines


def _markdown(brief: AnalysisBrief, jobs: dict[str, dict], *, reviewer: bool = False) -> str:
    def source(evidence: JobEvidence) -> str:
        job = jobs.get(evidence.job_id)
        if job is None:
            return f"- Posting {_markdown_text(evidence.job_id)}"
        title = _markdown_text(job["title"])
        company = job.get("company")
        if company:
            title += f" at {_markdown_text(company)}"
        if url := job.get("url"):
            href = url_quote(url, safe=":/?&=%#+@!")
            title = f"[{title}](<{href}>)"
        if not _matches_source(evidence, jobs):
            return f"- {title} (posting linked by the model)"
        return f"- {title}\n\n" + "\n".join(f"  > {_markdown_text(line)}" for line in evidence.quote.splitlines())

    sections = ["# Talent Market Brief", "## Summary", _markdown_text(brief.brief)]
    if brief.market_perspective and not reviewer:
        sections.append(_markdown_text(brief.market_perspective))
    if brief.consultant_brief and not reviewer:
        sections.extend(_consultant_markdown(brief.consultant_brief))
    sections.append("## Insights")
    sections.append("### Skills")
    if not brief.skills:
        sections.append("Insufficient posting evidence.")
    for finding in brief.skills:
        support = f"Supported by {_postings(len(finding.evidence))}."
        if reviewer:
            support += f" Confidence: {finding.confidence}."
        sections.extend((
            f"#### {_markdown_text(finding.label)}",
            support,
            *(source(evidence) for evidence in finding.evidence),
        ))
    sections.append("### Advertised pay")
    if disclosure := brief.salary.disclosure:
        if disclosure.rate is None:
            sections.append("The available posting text did not allow a pay disclosure rate to be measured.")
        else:
            sections.append(
                f"Observed base pay disclosure: {disclosure.disclosed_posting_count} of "
                f"{_postings(disclosure.reviewed_posting_count)} with available posting text "
                f"({disclosure.rate:.0%}). {_postings(disclosure.comparable_posting_count)} "
                "contributed to comparable pay groups."
            )
            sections.extend(source(evidence) for evidence in disclosure.evidence)
    if not brief.salary.groups:
        sections.append("Insufficient comparable pay evidence.")
    for group in brief.salary.groups:
        support = f"{_pay_band(group)} across {_postings(group.posting_count)}."
        if group.confidence:
            support += f" Confidence: {group.confidence}."
        sections.append(support)
        if group.lower_bound_distribution and group.upper_bound_distribution:
            sections.append(_distribution_text("Lower bound", group.lower_bound_distribution))
            sections.append(_distribution_text("Upper bound", group.upper_bound_distribution))
        sections.extend(source(evidence) for evidence in group.evidence)
    if brief.report_dimensions and brief.report_dimensions.experience_distribution and not reviewer:
        sections.extend(_experience_markdown(brief.report_dimensions.experience_distribution))
    if demand := brief.observed_demand:
        count = demand.employer_count
        employers = f"{count} identifiable {'employer' if count == 1 else 'employers'}"
        sections.extend(("## Observed demand", f"{_postings(demand.posting_count)} and {employers} in the retrieved sample."))
        if reviewer and demand.top_employers:
            sections.append("### Employers by posting count")
            sections.extend(
                f"- {_markdown_text(employer.name)} · {_postings(employer.posting_count)}"
                for employer in demand.top_employers
            )
        if demand.dated_posting_count is not None and demand.unknown_date_count is not None:
            sections.append("### Posting dates")
            if demand.earliest_posted_at and demand.latest_posted_at:
                date_range = demand.earliest_posted_at
                if demand.latest_posted_at != demand.earliest_posted_at:
                    date_range += f" to {demand.latest_posted_at}"
                sections.append(f"Reported posting dates for {_postings(demand.dated_posting_count)} · {date_range}.")
            sections.append(f"Unknown posting date for {_postings(demand.unknown_date_count)}.")
    if reviewer and brief.report_dimensions and brief.report_dimensions.experience_distribution:
        sections.extend(_experience_markdown(brief.report_dimensions.experience_distribution))
    if outlook := brief.hiring_outlook:
        sections.extend(("## Hiring outlook", f"**{outlook.label}**. {_markdown_text(outlook.reason)}"))
        sections.extend(source(evidence) for evidence in outlook.evidence)
    else:
        sections.extend(("## Hiring difficulty", _markdown_text(brief.hiring_difficulty.message)))
    if reviewer and brief.recommendations:
        sections.append("## Recommendations")
        rec = brief.recommendations
        if rec.titles:
            sections.append(f"Suggested title — {_markdown_text(rec.titles[0].label)}.")
        else:
            sections.append("Suggested title — insufficient posting evidence.")
        if rec.pay_bands:
            band = rec.pay_bands[0]
            lower, upper = band.lower_bound_distribution, band.upper_bound_distribution
            low = _readable_pay(lower.median if lower else band.minimum, band.currency)
            high = _readable_pay(upper.median if upper else band.maximum, band.currency)
            sections.append(f"Suggested annual base pay — {low}–{high}, based on {_postings(band.posting_count)}.")
        else:
            sections.append("Suggested annual base pay — insufficient comparable evidence in the requested currency.")
        lead = ", ".join(_markdown_text(skill.label) for skill in rec.top_skills)
        sections.append(f"Lead skills — {lead}." if lead else "Lead skills — insufficient posting evidence.")
    if reviewer:
        sections.extend((
            "## Run notes",
            f"Analysed {_postings(brief.reviewed_posting_count if brief.reviewed_posting_count is not None else brief.posting_count)}.",
        ))
        if notes := brief.run_notes:
            if plan := notes.search_plan:
                sections.append(
                    f"Search plan — {_markdown_text(plan.keywords)}, covering "
                    f"{plan.start_date} to {plan.end_date}, with a target of {_postings(plan.target_postings)}. "
                    f"{_postings(notes.dated_postings_in_window or 0).capitalize()} had dates in that window."
                )
            for record in notes.clarifications:
                questions = "\n".join(f"- {_markdown_text(question)}" for question in record.questions)
                sections.append(f"Questions asked\n{questions}\n\nAnswer — {_markdown_text(record.answer)}")
            if not notes.clarifications:
                sections.append("No clarification questions were recorded.")
            sections.extend(f"- {_markdown_text(assumption)}" for assumption in notes.assumptions)
    return "\n\n".join(sections) + "\n"


def has_experience_distribution(payload: dict) -> bool:
    return (payload.get("reportDimensions") or {}).get("experienceDistribution") is not None


def reviewer_analysis(
    payload: dict, jobs: dict[str, dict], *, role: str, currency: str | None,
) -> AnalysisBrief:
    """Build the local assessment export from the saved report and its posting snapshot."""
    report = AnalysisBrief.model_validate(payload)
    report.salary = _saved_annual_salary(
        report.salary, report.run_notes, legacy="annualObservations" not in (payload.get("salary") or {}),
    )
    annual = [group for group in report.salary.groups if group.period == "year"]
    selected_currency = currency.strip().upper() if currency else (annual[0].currency if len(annual) == 1 else None)
    groups = [group for group in annual if group.currency == selected_currency]
    points = [point for point in report.salary.annual_observations if point.currency == selected_currency]
    disclosure = report.salary.disclosure
    if disclosure:
        disclosure.comparable_posting_count = len({item.job_id for group in groups for item in group.evidence})
    report.salary = SalaryBrief(
        status="comparable" if groups else "insufficient", groups=groups,
        disclosure=disclosure, annualObservations=points,
    )
    for finding in [*report.skills, *groups]:
        verified = {item.job_id for item in finding.evidence if _matches_source(item, jobs)}
        finding.confidence = _confidence(verified, jobs)
    for finding in report.skills:
        finding.posting_count = len({item.job_id for item in finding.evidence})

    title = display_role(role) or "Requested role"
    recommendations = _recommendations(jobs, report.skills, report.salary)
    matching = next((item for item in recommendations.titles if item.label.casefold() == title.casefold()), None)
    suggested = matching or next(iter(recommendations.titles), None)
    recommendations.titles = [suggested] if suggested else []
    report.recommendations = recommendations
    report.observed_demand = _observed_demand(jobs)
    if not has_experience_distribution(payload):
        if distribution := _legacy_experience(report, jobs):
            dimensions = report.report_dimensions or ReportDimensions(workArrangements=[], qualifications=[])
            dimensions.experience_distribution = distribution
            report.report_dimensions = dimensions

    notes = report.run_notes
    overview = _summary(title, notes, reviewed_count=report.reviewed_posting_count) if notes else report.brief
    leaders = ", ".join(skill.label for skill in recommendations.top_skills)
    pay = (
        f"{disclosure.disclosed_posting_count} of {disclosure.reviewed_posting_count} ads with available text disclosed pay."
        if disclosure and disclosure.reviewed_posting_count
        else "The postings yielded no usable pay disclosure rate."
    )
    skills_summary = (
        f"The leading skills in the postings were {leaders}."
        if leaders else "The postings yielded no recurring skill signal."
    )
    report.brief = " ".join((overview, skills_summary, pay))
    report.consultant_brief = _consultant_brief(report, title, notes)
    if report.hiring_outlook is None:
        report.hiring_outlook = HiringOutlook(label="Insufficient evidence", reason="The saved report contains no supported hiring outlook.")
    reason = _clean_outlook_reason(report.hiring_outlook.reason) or "The postings yielded insufficient evidence to assess hiring difficulty."
    report.hiring_outlook.reason = " ".join(reason.split())
    report.markdown = _markdown(report, jobs, reviewer=True)
    return report


def _legacy_experience(report: AnalysisBrief, jobs: dict[str, dict]) -> ExperienceDistribution | None:
    # Match the original report's sample before independently reviewing saved descriptions.
    if len(jobs) != report.posting_count:
        return None
    reviewed = {job_id: job for job_id, job in jobs.items() if (job.get("description") or "").strip()}
    observations = []
    for job_id, job in reviewed.items():
        for quote, minimum, maximum in recover_requirements(job["description"]):
            observations.append(ExperienceObservation(
                jobId=job_id, quote=quote, minimum_years=minimum, maximum_years=maximum,
                scope="overall", demand="required",
            ))
    experience = _overall_experience([Extraction(skills=[], pay=[], experience_requirements=observations)], reviewed)
    return _experience_distribution(experience, len(reviewed))


def public_analysis(
    payload: dict, role: str | None = None, *, saved_jobs: dict[str, dict] | None = None,
) -> dict:
    public = {
        key: value for key, value in payload.items()
        if key not in {"runNotes", "broaderKeywords", "moreEvidenceReason", "hiringPatterns", "recommendations"}
    }
    try:
        report = AnalysisBrief.model_validate(payload)
    except ValidationError:
        report = None
    summary = public.get("brief", "")
    perspective = public.get("marketPerspective")
    consultant = None
    pay_groups_changed = False
    recovered_experience = None
    is_saved_format = report is not None and "annualObservations" not in (payload.get("salary") or {})
    if report is not None:
        distribution = report.report_dimensions.experience_distribution if report.report_dimensions else None
        if distribution is None and saved_jobs is not None:
            recovered_experience = distribution = _legacy_experience(report, saved_jobs)
        if distribution is not None:
            dimensions = public.get("reportDimensions") or {"workArrangements": [], "qualifications": []}
            public["reportDimensions"] = {
                **dimensions, "experienceDistribution": distribution.model_dump(mode="json"),
            }
        notes = report.run_notes
        title = role or (notes.keywords if notes else "")
        if not title and report.recommendations and report.recommendations.titles:
            title = report.recommendations.titles[0].label
        salary = _saved_annual_salary(report.salary, notes, legacy=is_saved_format)
        pay_groups_changed = salary.groups != report.salary.groups
        if is_saved_format or salary is not report.salary:
            report.salary = salary
            public["salary"] = report.salary.model_dump(mode="json", by_alias=True, exclude_none=True)
        if notes and (is_saved_format or not perspective):
            summary = _summary(title, notes, reviewed_count=report.reviewed_posting_count)
        perspective = perspective or _market_perspective(report, title)
        public["brief"] = summary
        public["marketPerspective"] = perspective
        if not public.get("jobDescription") or (notes and "role on [team name]. You’ll own [" in public["jobDescription"]):
            public["jobDescription"] = _job_description(report, title)
        if not public.get("consultantBrief") or is_saved_format:
            consultant = _consultant_brief(report, title, notes)
            public["consultantBrief"] = consultant.model_dump(mode="json")
        elif pay_groups_changed and report.consultant_brief:
            compensation = _consultant_brief(report, title, notes).compensation
            public["consultantBrief"] = {**public["consultantBrief"], "compensation": compensation}
    outlook = public.get("hiringOutlook")
    if outlook:
        reason = _clean_outlook_reason(outlook["reason"]) or "A directional outlook could not be supported."
        public["hiringOutlook"] = {**outlook, "reason": reason}
    difficulty = public.get("hiringDifficulty")
    if difficulty:
        public["hiringDifficulty"] = {**difficulty, "message": _clean_outlook_reason(difficulty["message"])}
    markdown = public.get("markdown")
    if markdown:
        intro, separator, rest = markdown.partition("## Summary\n\n")
        if separator:
            _, next_section, remaining = rest.partition("\n\n## ")
            prose = [_markdown_text(summary)]
            if perspective:
                prose.append(_markdown_text(perspective))
            markdown = intro + separator + "\n\n".join(prose) + next_section + remaining
        markdown = re.sub(r"(?ms)^### Hiring patterns\n.*?(?=^#{2,3} |\Z)", "", markdown)
        markdown = re.sub(r"(?ms)^## Recommendations\n.*?(?=^## |\Z)", "", markdown)
        markdown = re.sub(r"(?ms)^### Employers by posting count\n.*?(?=^#{2,3} |\Z)", "", markdown)
        markdown = re.sub(r"(?m)^## Run notes\n[\s\S]*\Z", "", markdown)
        markdown = re.sub(
            r"(?m)^(Supported by \d+ postings?\.) Confidence: (?:High|Medium|Low)\.$",
            r"\1",
            markdown,
        )
        markdown = _clean_outlook_reason(markdown)
        if consultant and is_saved_format:
            markdown = re.sub(r"(?ms)^## Market activity\n.*?(?=^## Insights|\Z)", "", markdown)
        if pay_groups_changed and not is_saved_format:
            compensation = public["consultantBrief"]["compensation"]
            markdown = re.sub(
                r"(?ms)^## Compensation\n.*?(?=^## |\Z)",
                lambda _match: "## Compensation\n\n" + _markdown_text(compensation) + "\n\n",
                markdown,
            )
        if (is_saved_format or pay_groups_changed) and report is not None:
            target = "### Advertised pay\n"
            disclosure = report.salary.disclosure
            pay_summary = []
            if disclosure is not None:
                pay_summary.append(f"{disclosure.disclosed_posting_count} of {disclosure.reviewed_posting_count} ads disclosed pay.")
            for group in report.salary.groups:
                if group.period != "year":
                    continue
                pay_summary.append(f"{_pay_band(group)} across {_postings(group.posting_count)}.")
                if group.lower_bound_distribution and group.upper_bound_distribution:
                    pay_summary.append(_distribution_text("Lower bound", group.lower_bound_distribution))
                    pay_summary.append(_distribution_text("Upper bound", group.upper_bound_distribution))

            def saved_pay_section(match: re.Match[str]) -> str:
                citations = []
                if not is_saved_format:
                    citations = re.findall(r"(?m)^(?:- |  > ).*(?:\n\n?  > .*)*", match[0])
                return target + "\n" + "\n\n".join([*pay_summary, *citations]) + "\n\n"

            markdown = re.sub(r"(?ms)^### Advertised pay\n.*?(?=^#{2,3} |\Z)", saved_pay_section, markdown)
        if consultant and "## Insights" in markdown:
            markdown = markdown.replace("## Insights", "\n\n".join(_consultant_markdown(consultant)) + "\n\n## Insights", 1)
        if recovered_experience is not None and "### Advertised experience\n" not in markdown:
            experience_markdown = "\n\n".join(_experience_markdown(recovered_experience))
            before, separator, after = markdown.partition("## Observed demand\n")
            markdown = f"{before.rstrip()}\n\n{experience_markdown}\n\n{separator}{after}"
        public["markdown"] = markdown.rstrip() + "\n"
    return public


def _review_context(state: RetrievalState) -> dict:
    jobs = state["jobs"]
    context = {
        "keywords": state["search_keywords"],
        "role": state.get("request", {}).get("role") or state["search_keywords"],
        "markets": [cohort["label"] for cohort in state["cohorts"] if cohort.get("searched", True)],
        "retrieved_posting_count": len(jobs),
        "constraints": {
            key: state["request"][key]
            for key in ("seniority", "workArrangement", "request")
            if key in state.get("request", {})
        },
    }
    if saved_plan := state.get("search_plan"):
        plan = SearchPlan.model_validate(saved_plan)
        context["search_plan"] = {**saved_plan, "datedPostingsInWindow": plan.dated_postings_in_window(jobs)}
    return context


def _parallel_extraction_batches(
    jobs: list[dict], context: dict, token_batch: TokenBatch, *, rate_limit: int | None, max_concurrency: int,
) -> list[tuple[list[dict], int]]:
    budget = run_model_budget.get()
    if budget is None or not rate_limit:
        return []
    headers = azure_response_headers.get() or {}
    slots = min(len(jobs), max_concurrency)
    remaining_requests = headers.get("x-ratelimit-remaining-requests", "")
    if remaining_requests.isdecimal():
        slots = min(slots, int(remaining_requests))
    if slots < 2:
        return []

    # Use the same input headroom as ordinary token packing for the whole wave.
    quota = rate_limit * ANALYSIS_CONTEXT_SHARE_PERCENT // 100
    remaining_tokens = headers.get("x-ratelimit-remaining-tokens", "")
    if remaining_tokens.isdecimal():
        quota = min(quota, int(remaining_tokens))

    groups = []
    remaining = jobs
    for parts in range(slots, 1, -1):
        boundary = token_batch.split_at(remaining, context, parts=parts)
        groups.append(remaining[:boundary])
        remaining = remaining[boundary:]
    groups.append(remaining)

    inputs = [token_batch.size(group, context) for group in groups]
    total = sum(inputs)
    output = min(budget.available_output_tokens(total), quota - total)
    expected = total * (100 - ANALYSIS_CONTEXT_SHARE_PERCENT) // ANALYSIS_CONTEXT_SHARE_PERCENT
    if output < expected:
        return []
    return [(group, output * estimate // total) for group, estimate in zip(groups, inputs, strict=True)]


async def review_postings(
    model: BaseChatModel, state: RetrievalState, *, on_event: Callable[[str, dict], None] | None = None,
    screen: bool = False, max_concurrency: int = MAX_CONCURRENT_EXTRACTIONS,
) -> list[Extraction]:
    model = without_transport_retries(model)
    jobs = state["jobs"]
    analysed_ids = set(state.get("analysed_job_ids", []))
    postings = [job for job_id, job in jobs.items() if job_id not in analysed_ids]
    previous = [Extraction.model_validate(item) for item in state.get("extracted_evidence", [])]
    skill_postings: dict[str, dict[str, None]] = defaultdict(dict)
    skill_labels: dict[str, str] = {}

    def publish_skills(findings: list[Finding], *, seed: bool = False) -> None:
        for finding in findings:
            label = " ".join(finding.label.split())
            key = " ".join(label.casefold().split())
            skill_labels.setdefault(key, label)
            citations = skill_postings[key]
            last_added = None
            for evidence in finding.evidence:
                if evidence.job_id not in jobs:
                    continue
                if evidence.job_id in citations:
                    continue
                citations[evidence.job_id] = None
                last_added = evidence.job_id
            if (
                last_added is not None and on_event is not None and not seed
                and len(citations) >= MIN_REPEATED_EVIDENCE_POSTINGS
            ):
                on_event("skill", {
                    "key": key, "label": label, "jobId": last_added, "postingCount": len(citations),
                })

    for extraction in previous:
        publish_skills(extraction.skills, seed=True)
    context = _review_context(state)
    emitted_exclusions = {job_id for item in previous for job_id in item.excluded_postings}
    def publish_exclusions(exclusions: dict[str, str]) -> None:
        for job_id, reason in exclusions.items():
            if job_id not in emitted_exclusions:
                emitted_exclusions.add(job_id)
                if on_event is not None:
                    on_event("job_excluded", {"id": job_id, "reason": reason})

    new_extractions = []
    if postings:
        if not uses_gpt5_reference_budget(model):
            max_concurrency = 1
        rate_limit = state.get("model_token_rate_limit")
        token_batch = TokenBatch.for_model(model, rate_limit)
        on_skills = publish_skills if on_event is not None else None

        async def extract(group: list[dict], allowance: int) -> list[Extraction]:
            batch_tag = extraction_batch_id.set(uuid4().hex)
            try:
                return await _extract_available(
                    model, group, context, token_batch=replace(token_batch), on_skills=on_skills,
                    on_excluded=publish_exclusions, output_allowance=allowance,
                )
            finally:
                extraction_batch_id.reset(batch_tag)

        offset = 0
        while offset < len(postings):
            if not await continue_retrieval():
                new_extractions.append(await _incomplete_extraction(
                    {job["id"]: job for job in postings[offset:]}, context, "run finished early",
                ))
                break
            context["known_skills"] = [
                skill_labels[key] for key, citations in skill_postings.items()
                if len(citations) >= MIN_REPEATED_EVIDENCE_POSTINGS
            ]
            batch = token_batch.next_batch(postings, offset, context)
            offset += len(batch)
            if screen:
                excluded = await _screen_postings(model, batch, context)
                if excluded:
                    publish_exclusions(excluded)
                    new_extractions.append(Extraction(
                        skills=[], pay=[], batch_has_postings=False, excluded_postings=excluded,
                    ))
                    batch = [job for job in batch if job["id"] not in excluded]
                if not batch:
                    continue
            wave = _parallel_extraction_batches(
                batch, context, token_batch, rate_limit=rate_limit, max_concurrency=max_concurrency,
            )
            if wave:
                await trace_event("analysis.parallel", {"batchSizes": [len(group) for group, _ in wave]})
                tasks = [asyncio.create_task(extract(group, allowance)) for group, allowance in wave]
                try:
                    batches = await asyncio.gather(*tasks)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                reviewed_batch = [result for batch_result in batches for result in batch_result]
            else:
                reviewed_batch = await _extract_available(
                    model, batch, context, on_skills=on_skills,
                    on_excluded=publish_exclusions, token_batch=token_batch,
                )
            if on_event is None:
                for extraction in reviewed_batch:
                    publish_skills(extraction.skills, seed=True)
            new_extractions.extend(reviewed_batch)
    extractions = [*previous, *new_extractions]
    newly_failed = {job_id for result in new_extractions for job_id in result.failed_posting_ids}
    recovered = {job["id"] for job in postings} - newly_failed
    for result in previous:
        result.failed_posting_ids = [job_id for job_id in result.failed_posting_ids if job_id not in recovered]

    return extractions


async def analyse_postings(
    model: BaseChatModel, state: RetrievalState, *, on_summarizing: Callable[[], None] | None = None,
    on_event: Callable[[str, dict], None] | None = None,
) -> tuple[AnalysisBrief, list[dict]]:
    model = without_transport_retries(model)
    jobs = state["jobs"]
    context = _review_context(state)
    extractions = await review_postings(model, state, on_event=on_event)
    control = run_control.get()
    if control is not None:
        await control.wait()
        control.finalizing = True
    excluded = {job_id for item in extractions for job_id in item.excluded_postings if job_id in jobs}
    retrieved_count = len(jobs)
    failed_posting_ids = {job_id for item in extractions for job_id in item.failed_posting_ids if job_id in jobs}
    jobs = {job_id: job for job_id, job in jobs.items() if job_id not in excluded and job_id not in failed_posting_ids}
    if on_summarizing is not None:
        on_summarizing()
    skills = _findings([finding for result in extractions for finding in result.skills], jobs, skills=True)
    if len(jobs) >= MIN_REPEATED_EVIDENCE_POSTINGS:
        skills = [finding for finding in skills if finding.posting_count >= MIN_REPEATED_EVIDENCE_POSTINGS]
    if on_event is not None:
        on_event("skills", {"skills": [
            {"key": " ".join(finding.label.casefold().split()), "label": finding.label,
             "jobId": finding.evidence[0].job_id, "postingCount": len(finding.evidence)}
            for finding in skills
        ]})
    salary = _salary(
        [item for result in extractions for item in result.pay],
        [item for result in extractions for item in result.pay_disclosures],
        jobs,
        failed_posting_ids=failed_posting_ids,
    )
    posting_batches = [item for item in extractions if item.batch_has_postings]
    role = state.get("request", {}).get("role") or state["search_keywords"]
    outlook = posting_batches[0].outlook if len(posting_batches) == 1 else None
    outlook_failed = bool(failed_posting_ids and outlook is None)
    notes = _run_notes({**state, "jobs": jobs})
    if failed_posting_ids and not jobs:
        raise AnalysisError("The model could not complete analysis on any of the retrieved postings.")
    reviewed = jobs
    experience = _overall_experience(extractions, reviewed)
    brief = AnalysisBrief(
        postingCount=notes.posting_count,
        exploredPostingCount=retrieved_count,
        excludedPostingIds=sorted(excluded),
        unreviewedPostingIds=sorted(failed_posting_ids),
        requestedCurrency=state.get("request", {}).get("currency"),
        reviewedPostingCount=len(jobs),
        brief=_summary(role, notes, reviewed_count=len(jobs)),
        skills=skills,
        reportDimensions=_report_dimensions(extractions, reviewed, experience),
        salary=salary,
        recommendations=_recommendations(jobs, skills, salary),
        runNotes=notes,
        observedDemand=_observed_demand(jobs),
        hiringDifficulty=HiringDifficulty(
            status="unavailable", message="Hiring outlook could not be assessed. Other findings are available.",
        ),
        markdown="",
    )
    brief.job_description = _job_description(brief, role, state.get("request", {}).get("workArrangement"))
    if posting_batches:
        payload = _combined_findings(context, skills, salary, jobs, experience, role=role, retrieved_count=retrieved_count)
        payload["job_description_draft"] = brief.job_description
        try:
            assessed, revised_draft = await _assess_outlook(model, payload, jobs)
        except AnalysisError:
            outlook_failed = outlook is None
        else:
            outlook = assessed or outlook
            if assessed is not None or revised_draft is not None:
                outlook_failed = outlook is None
            if revised_draft:
                brief.job_description = revised_draft
    if outlook is None and not outlook_failed:
        outlook = HiringOutlook(
            label="Insufficient evidence",
            reason="The retrieved postings did not support a directional hiring outlook.",
        )
    if outlook is not None:
        brief.hiring_outlook = outlook
        brief.hiring_difficulty = HiringDifficulty(
            status="insufficient" if outlook.label == "Insufficient evidence" else "assessed",
            message=f"{outlook.label}. {outlook.reason}",
        )
    brief.consultant_brief = _consultant_brief(brief, role, notes)
    brief.market_perspective = _market_perspective(brief, role)
    if (plan := notes.search_plan) and len(jobs) < plan.target_postings:
        brief.market_perspective = (
            f"This brief covers {len(jobs)} of {plan.target_postings} planned postings. "
        ) + brief.market_perspective
    brief.markdown = _markdown(brief, jobs)
    return brief, [item.model_dump(mode="json", by_alias=True) for item in extractions]
