"""Contracts for retrieval requests, job evidence, and graph state."""

from typing import Annotated, Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
CountryCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z]{2}$")]
Status = Literal["retrieved", "empty", "failed", "unavailable"]


class NearbyCity(BaseModel):
    id: int
    name: NonBlank
    country: CountryCode
    region: str
    latitude: float
    longitude: float
    population: int
    distance_km: float = Field(alias="distanceKm")


class StartRetrieval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: NonBlank | None = None
    location: NonBlank | None = None
    country: CountryCode | None = None
    request: NonBlank | None = None
    seniority: NonBlank | None = None
    work_arrangement: NonBlank | None = Field(default=None, alias="workArrangement")
    currency: NonBlank | None = None
    radius_km: PositiveInt | None = Field(default=None, alias="radiusKm")
    latitude: float | None = None
    longitude: float | None = None
    nearby_cities: list[NearbyCity] = Field(default_factory=list, alias="nearbyCities")


class AnswerQuestions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID = Field(alias="threadId")
    answer: NonBlank


class LoadMore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID = Field(alias="threadId")
    load_more: Literal[True] = Field(alias="loadMore")


class SearchTerms(BaseModel):
    keywords: NonBlank = Field(description="Adzuna search keywords for the requested role.")
    country: CountryCode = Field(description="Adzuna country code, such as gb for the United Kingdom.")
    location: NonBlank | None = Field(default=None, description="Requested place name, or null for an explicitly country-wide search.")


class Job(BaseModel):
    id: NonBlank
    title: NonBlank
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
    location: str | None
    distance: int | None
    next_page: int
    fetched_rows: int
    has_more: bool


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
    search_terms: dict
    cohorts: list[Cohort]
    jobs: dict[str, dict]
    outcome: Outcome
