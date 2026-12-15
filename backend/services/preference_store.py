"""Browser-scoped defaults shared across LangGraph runs."""

from typing import Literal
from uuid import UUID

from langgraph.store.base import BaseStore
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from backend.types.retrieval import NonBlank, StartRetrieval


class RunPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: NonBlank | None = None
    work_arrangement: NonBlank | None = Field(default=None, alias="workArrangement")
    sources: list[NonBlank] | None = None
    target_postings: PositiveInt | None = Field(default=None, alias="targetPostings")

    def apply(self, intake: StartRetrieval, available_sources: set[str]) -> StartRetrieval:
        defaults = self.model_dump(exclude_none=True)
        if self.sources is not None:
            defaults["sources"] = [source for source in self.sources if source in available_sources] or None
        return intake.model_copy(update={key: value for key, value in defaults.items() if key not in intake.model_fields_set})

    @classmethod
    def from_intake(cls, intake: StartRetrieval) -> "RunPreferences":
        return cls.model_validate(intake.model_dump(by_alias=True, include=set(cls.model_fields)))


class PreferenceStore:
    def __init__(self, store: BaseStore):
        self.store = store

    @staticmethod
    def namespace(browser: UUID) -> tuple[Literal["scout_preferences"], str]:
        return ("scout_preferences", str(browser))

    async def get(self, browser: UUID) -> RunPreferences | None:
        item = await self.store.aget(self.namespace(browser), "defaults")
        return RunPreferences.model_validate(item.value) if item else None

    async def save(self, browser: UUID, preferences: RunPreferences) -> None:
        await self.store.aput(self.namespace(browser), "defaults", preferences.model_dump(mode="json", by_alias=True))

    async def forget(self, browser: UUID) -> None:
        await self.store.adelete(self.namespace(browser), "defaults")
