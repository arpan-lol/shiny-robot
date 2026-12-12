"""Contracts for retrieval requests, job evidence, and graph state."""

from typing import Annotated, Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
CountryCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z]{2}$")]
Status = Literal["retrieved", "empty", "failed", "unavailable"]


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


class AnswerQuestions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID = Field(alias="threadId")
    answer: NonBlank


class LoadMore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID = Field(alias="threadId")
    load_more: Literal[True] = Field(alias="loadMore")


class SearchKeywords(BaseModel):
    keywords: NonBlank = Field(description="Search keywords for the requested role.")


class SearchTerms(SearchKeywords):
    country: CountryCode = Field(description="Two-letter country code, such as gb for the United Kingdom.")
    location: NonBlank | None = Field(default=None, description="Requested place name, or null for an explicitly country-wide search.")


class Job(BaseModel):
    id: NonBlank
    title: NonBlank
    source: str | None = None
    company: str | None = None
    location: str | None = None
    url: str | None = None
    description: str | None = None
    salary_min: float | None = Field(default=None, serialization_alias="salaryMin")
    salary_max: float | None = Field(default=None, serialization_alias="salaryMax")
    salary_predicted: bool | None = Field(default=None, serialization_alias="salaryPredicted")
    created: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    cohorts: list[str] = Field(default_factory=list)


class Cohort(TypedDict):
    label: str
    country: str
    location: str | None
    kind: Literal["city", "state", "unstructured"]
    has_more: bool
    cursor: str | None


class Outcome(TypedDict):
    status: Status
    hasMore: bool
    message: NotRequired[str]


class Clarification(TypedDict):
    questions: list[str]
    answer: str


class RetrievalState(TypedDict, total=False):
    request: dict
    history: list[Clarification]
    questions: list[str]
    search_keywords: str
    cohorts: list[Cohort]
    jobs: dict[str, dict]
    outcome: Outcome
