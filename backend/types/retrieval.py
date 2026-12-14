"""Contracts for retrieval requests, job evidence, and graph state."""

from datetime import date
from typing import Annotated, Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt, StringConstraints, model_validator

from backend.config import DEFAULT_TARGET_POSTINGS

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
CountryCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z]{2}$")]
Status = Literal["retrieved", "empty", "failed", "unavailable", "analysed", "analysis_failed"]


class SearchPlace(BaseModel):
    id: str | int
    kind: Literal["city", "state"]
    name: NonBlank
    country: CountryCode
    region: str | None = None


class StartRetrieval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: NonBlank | None = None
    location: NonBlank | None = None
    country: CountryCode | None = None
    request: NonBlank | None = None
    seniority: NonBlank | None = None
    work_arrangement: NonBlank | None = Field(default=None, alias="workArrangement")
    currency: NonBlank | None = None
    places: list[SearchPlace] = Field(default_factory=list)
    sources: list[NonBlank] | None = None
    target_postings: PositiveInt = Field(default=DEFAULT_TARGET_POSTINGS, alias="targetPostings", strict=True)


class ClarificationField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: NonBlank
    label: NonBlank
    type: Literal["text", "select"]
    options: list[NonBlank]


class ClarificationAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: NonBlank | None = None
    answers: dict[NonBlank, NonBlank] | None = None

    @model_validator(mode="after")
    def validate_choice(self):
        if bool(self.answer) == bool(self.answers):
            raise ValueError("Provide one answer or the completed form.")
        return self


class AnswerQuestions(ClarificationAnswer):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID = Field(alias="threadId")


class AnalyseRetrieval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID = Field(alias="threadId")
    analyse: Literal[True]


RetrievalRequest = StartRetrieval | AnswerQuestions | AnalyseRetrieval


class SearchKeywords(BaseModel):
    keywords: NonBlank = Field(description="Search keywords for the requested role.")


class SearchTerms(SearchKeywords):
    country: CountryCode = Field(description="Two-letter country code, such as gb for the United Kingdom.")
    location: NonBlank | None = Field(default=None, description="Requested place name, or null for an explicitly country-wide search.")


class Job(BaseModel):
    id: NonBlank
    title: NonBlank
    source: str | None = None
    logo: str | None = None
    company: str | None = None
    location: str | None = None
    url: str | None = None
    description: str | None = None
    advertised_pay: str | None = Field(default=None, serialization_alias="advertisedPay")
    advertised_experience: str | None = Field(default=None, serialization_alias="advertisedExperience")
    salary_min: float | None = Field(default=None, serialization_alias="salaryMin")
    salary_max: float | None = Field(default=None, serialization_alias="salaryMax")
    salary_predicted: bool | None = Field(default=None, serialization_alias="salaryPredicted")
    created: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    cohorts: list[str] = Field(default_factory=list)


class JobEvidence(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    job_id: NonBlank = Field(alias="jobId")
    # Preserve the quoted text verbatim for source verification.
    quote: str = Field(min_length=1)
    source_skill: NonBlank | None = Field(default=None, alias="sourceSkill", exclude_if=lambda value: value is None)


class Finding(BaseModel):
    label: NonBlank
    evidence: list[JobEvidence] = Field(min_length=1)


EvidenceConfidence = Literal["High", "Medium", "Low"]


class ReportFinding(Finding):
    model_config = ConfigDict(serialize_by_alias=True)
    posting_count: int | None = Field(default=None, alias="postingCount")
    confidence: EvidenceConfidence | None = None


PayPeriod = Literal["hour", "day", "week", "month", "year"]


class SalaryDistribution(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    median: PositiveFloat
    q1: PositiveFloat
    q3: PositiveFloat


class SalaryGroup(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True, allow_inf_nan=False)

    currency: NonBlank
    period: PayPeriod
    posting_count: int = Field(alias="postingCount")
    minimum: PositiveFloat
    maximum: PositiveFloat
    evidence: list[JobEvidence]
    confidence: EvidenceConfidence | None = None
    lower_bound_distribution: SalaryDistribution | None = Field(default=None, alias="lowerBoundDistribution")
    upper_bound_distribution: SalaryDistribution | None = Field(default=None, alias="upperBoundDistribution")


class PayDisclosure(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    reviewed_posting_count: int = Field(alias="reviewedPostingCount")
    disclosed_posting_count: int = Field(alias="disclosedPostingCount")
    comparable_posting_count: int = Field(alias="comparablePostingCount")
    rate: float | None
    evidence: list[JobEvidence]


PayKind = Literal["range", "fixed", "minimum", "maximum", "midpoint"]


class AnnualPayPoint(JobEvidence):
    model_config = ConfigDict(allow_inf_nan=False)

    currency: NonBlank
    kind: PayKind
    minimum: PositiveFloat | None = None
    maximum: PositiveFloat | None = None
    estimated: bool = False
    period_assumed: bool | None = Field(default=None, alias="periodAssumed")


class SalaryBrief(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    status: Literal["comparable", "insufficient"]
    groups: list[SalaryGroup]
    disclosure: PayDisclosure | None = None
    annual_observations: list[AnnualPayPoint] = Field(default_factory=list, alias="annualObservations")


class HiringDifficulty(BaseModel):
    status: Literal["assessed", "insufficient", "unavailable"] = "insufficient"
    message: NonBlank


class EmployerDemand(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)
    name: NonBlank
    posting_count: int = Field(alias="postingCount")


class ObservedDemand(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)
    posting_count: int = Field(alias="postingCount")
    employer_count: int = Field(alias="employerCount")
    top_employers: list[EmployerDemand] | None = Field(default=None, alias="topEmployers")
    dated_posting_count: int | None = Field(default=None, alias="datedPostingCount")
    unknown_date_count: int | None = Field(default=None, alias="unknownDateCount")
    earliest_posted_at: str | None = Field(default=None, alias="earliestPostedAt")
    latest_posted_at: str | None = Field(default=None, alias="latestPostedAt")


HiringOutlookLabel = Literal["Favourable", "Competitive", "Hard to fill", "Insufficient evidence"]


class HiringOutlook(BaseModel):
    label: HiringOutlookLabel
    reason: NonBlank
    evidence: list[JobEvidence] = Field(default_factory=list)


class Recommendations(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)
    titles: list[ReportFinding]
    pay_bands: list[SalaryGroup] = Field(alias="payBands")
    top_skills: list[ReportFinding] = Field(alias="topSkills")


class ClarificationRecord(BaseModel):
    questions: list[NonBlank]
    answer: NonBlank


class SearchPlan(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    keywords: NonBlank
    start_date: date = Field(alias="startDate")
    end_date: date = Field(alias="endDate")
    target_postings: PositiveInt = Field(alias="targetPostings")

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.start_date > self.end_date:
            raise ValueError("The search start date must be on or before the end date.")
        return self

    def dated_postings_in_window(self, jobs: dict[str, dict]) -> int:
        count = 0
        for job in jobs.values():
            try:
                posting_date = date.fromisoformat((job.get("created") or "")[:10])
            except ValueError:
                continue
            count += self.start_date <= posting_date <= self.end_date
        return count


class RunNotes(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)
    posting_count: int = Field(alias="postingCount")
    more_pages_available: bool = Field(alias="morePagesAvailable")
    keywords: NonBlank
    markets: list[NonBlank]
    clarifications: list[ClarificationRecord]
    assumptions: list[NonBlank]
    search_plan: SearchPlan | None = Field(default=None, alias="searchPlan")
    dated_postings_in_window: int | None = Field(default=None, alias="datedPostingsInWindow")


class ConsultantBrief(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    market_read: str = Field(alias="marketRead")
    role_positioning: str = Field(alias="rolePositioning")
    requirements: str
    compensation: str
    publication_plan: str = Field(alias="publicationPlan")
    client_decisions: str = Field(alias="clientDecisions")


class QualificationComparison(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    label: NonBlank
    required_posting_count: int = Field(alias="requiredPostingCount")
    preferred_posting_count: int = Field(alias="preferredPostingCount")
    required_evidence: list[JobEvidence] = Field(alias="requiredEvidence")
    preferred_evidence: list[JobEvidence] = Field(alias="preferredEvidence")


class ExperienceMinimumGroup(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    minimum_years: float = Field(alias="minimumYears")
    posting_count: int = Field(alias="postingCount")
    evidence: list[JobEvidence]


class ExperienceDistribution(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    reviewed_posting_count: int = Field(alias="reviewedPostingCount")
    posting_count: int = Field(alias="postingCount")
    median_minimum_years: float | None = Field(default=None, alias="medianMinimumYears")
    groups: list[ExperienceMinimumGroup]


class ReportDimensions(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    work_arrangements: list[ReportFinding] = Field(alias="workArrangements")
    qualifications: list[QualificationComparison]
    experience_by_role_level: list["ExperienceByRoleLevel"] = Field(default_factory=list, alias="experienceByRoleLevel")
    experience_distribution: ExperienceDistribution | None = Field(default=None, alias="experienceDistribution")


class ExperienceByRoleLevel(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    level: NonBlank
    posting_count: int = Field(alias="postingCount")
    minimum_years: float = Field(alias="minimumYears")
    median_years: float = Field(alias="medianYears")
    maximum_years: float = Field(alias="maximumYears")
    evidence: list[JobEvidence]


class AnalysisBrief(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    posting_count: int = Field(alias="postingCount")
    explored_posting_count: int | None = Field(default=None, alias="exploredPostingCount")
    excluded_posting_ids: list[str] = Field(default_factory=list, alias="excludedPostingIds", exclude_if=lambda value: not value)
    unreviewed_posting_ids: list[str] = Field(default_factory=list, alias="unreviewedPostingIds", exclude_if=lambda value: not value)
    requested_currency: str | None = Field(default=None, alias="requestedCurrency")
    reviewed_posting_count: int | None = Field(default=None, alias="reviewedPostingCount")
    brief: NonBlank
    market_perspective: str | None = Field(default=None, alias="marketPerspective")
    job_description: str | None = Field(default=None, alias="jobDescription")
    consultant_brief: ConsultantBrief | None = Field(default=None, alias="consultantBrief")
    skills: list[ReportFinding]
    report_dimensions: ReportDimensions | None = Field(default=None, alias="reportDimensions")
    salary: SalaryBrief
    recommendations: Recommendations | None = None
    run_notes: RunNotes | None = Field(default=None, alias="runNotes")
    observed_demand: ObservedDemand | None = Field(default=None, alias="observedDemand")
    hiring_outlook: HiringOutlook | None = Field(default=None, alias="hiringOutlook")
    hiring_difficulty: HiringDifficulty = Field(alias="hiringDifficulty")
    markdown: str


class Cohort(TypedDict):
    searched: NotRequired[bool]
    label: str
    country: str
    location: str | None
    kind: Literal["city", "state", "unstructured"]
    has_more: bool
    cursor: str | None
    naukri_experience: NotRequired[str]
    internship_only: NotRequired[bool]
    naukri_result_goal: NotRequired[int]


class Outcome(TypedDict):
    status: Status
    hasMore: bool
    message: NotRequired[str]


class Clarification(TypedDict):
    questions: list[str]
    answer: str
    answers: NotRequired[dict[str, str]]


class SourceAreaProgress(TypedDict):
    attempts: int
    cursor: str | None
    has_more: bool
    seen_cursors: NotRequired[list[str]]


class SourceProgress(TypedDict, total=False):
    attempts: int
    unavailable: bool
    areas: dict[str, SourceAreaProgress]


class RetrievalState(TypedDict, total=False):
    model_token_rate_limit: int
    broader_queries: list[str]
    tried_queries: list[str]
    source_attempts: dict[str, int]
    source_errors: list[str]
    clarification_fields: list[dict]
    provider_calls: int
    provider_progress: dict[str, SourceProgress]
    analysed_job_ids: list[str]
    extracted_evidence: list[dict]
    review_stopped: bool
    retrieval_stop: str | None
    request: dict
    history: list[Clarification]
    questions: list[str]
    search_keywords: str
    search_plan: dict
    cohorts: list[Cohort]
    jobs: dict[str, dict]
    outcome: Outcome
    action: Literal["search", "analyse"]
    analysis: dict | None
    analysis_error: str | None
