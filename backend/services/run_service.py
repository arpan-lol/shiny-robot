"""Persist run history and stream events independently of the browser connection."""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.services.analysis_service import display_role
from backend.services.employer_feeds import country_name
from backend.services.retrieval_service import RetrievalService, clarification_value
from backend.services.trace_service import TraceStore
from backend.types.retrieval import (
    AnalyseRetrieval, AnswerQuestions, ClarificationAnswer, ClarificationField, LoadMore, RerunRetrieval,
    RetrievalRequest, StartRetrieval,
)

logger = logging.getLogger(__name__)
TERMINAL = {"completed", "failed", "interrupted"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS scout_runs (
    id uuid PRIMARY KEY,
    title text NOT NULL,
    description text,
    intake jsonb NOT NULL,
    status text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS scout_run_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES scout_runs(id),
    event text NOT NULL,
    payload jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS scout_run_event_sequence ON scout_run_events(run_id, id);
"""


class RunNotFound(Exception):
    pass


class RunConflict(Exception):
    pass


@dataclass(frozen=True)
class StoredEvent:
    id: int
    event: str
    payload: dict


class RunStore:
    def __init__(self, database_url: str):
        self._url = database_url
        self._redact = TraceStore(database_url).redact

    def initialize(self) -> None:
        with self._connect() as db:
            db.execute(SCHEMA)
            db.execute("""
                WITH stopped AS (
                    UPDATE scout_runs SET status = 'interrupted'
                    WHERE status NOT IN ('completed', 'failed', 'interrupted')
                    RETURNING id
                )
                INSERT INTO scout_run_events (run_id, event, payload)
                SELECT id, 'activity', %s FROM stopped
            """, (Jsonb({
                "phase": "interrupted", "message": "The server restarted before this run finished.",
            }),))

    def _connect(self):
        return psycopg.connect(self._url, row_factory=dict_row)

    def create(self, run_id: UUID, intake: dict, title: str, description: str | None) -> None:
        with self._connect() as db:
            db.execute("""
                INSERT INTO scout_runs (id, title, description, intake, status)
                VALUES (%s, %s, %s, %s, 'planning')
            """, (run_id, self._redact(title), self._redact(description), Jsonb(self._redact(intake))))

    def all(self) -> list[dict]:
        with self._connect() as db:
            return db.execute("""
                SELECT id, title, status, created_at AS "createdAt"
                FROM scout_runs ORDER BY created_at DESC
            """).fetchall()

    def get(self, run_id: UUID) -> dict:
        with self._connect() as db:
            row = db.execute("""
                SELECT id, title, description, intake, status, created_at AS "createdAt"
                FROM scout_runs WHERE id = %s
            """, (run_id,)).fetchone()
        if row is None:
            raise RunNotFound()
        return row

    def append(self, run_id: UUID, event: str, payload: dict, *, status: str | None = None, title: str | None = None) -> None:
        with self._connect() as db:
            if status or title:
                db.execute("""
                    UPDATE scout_runs SET status = COALESCE(%s, status), title = COALESCE(%s, title)
                    WHERE id = %s
                """, (status, self._redact(title), run_id))
            db.execute("""
                INSERT INTO scout_run_events (run_id, event, payload) VALUES (%s, %s, %s)
            """, (run_id, event, Jsonb(self._redact(payload))))

    def after(self, run_id: UUID, last_id: int) -> list[StoredEvent]:
        with self._connect() as db:
            rows = db.execute("""
                SELECT id, event, payload FROM scout_run_events WHERE run_id = %s AND id > %s ORDER BY id
            """, (run_id, last_id)).fetchall()
        return [StoredEvent(**row) for row in rows]

    def latest_analysis(self, run_id: UUID) -> StoredEvent | None:
        with self._connect() as db:
            row = db.execute("""
                SELECT id, event, payload FROM scout_run_events
                WHERE run_id = %s AND event = 'analysis' ORDER BY id DESC LIMIT 1
            """, (run_id,)).fetchone()
        return StoredEvent(**row) if row else None

    def jobs_through(self, run_id: UUID, event_id: int) -> dict[str, dict]:
        with self._connect() as db:
            rows = db.execute("""
                SELECT DISTINCT ON (payload->>'id') payload
                FROM scout_run_events
                WHERE run_id = %s AND event = 'job' AND id <= %s AND payload->>'id' IS NOT NULL
                ORDER BY payload->>'id', id DESC
            """, (run_id, event_id)).fetchall()
        return {row["payload"]["id"]: row["payload"] for row in rows}


def run_title(role: str | None, locations: list[str]) -> str:
    title = display_role(role) if role else "Hiring request"
    return f"{title} in {', '.join(country_name(location) for location in locations)}" if locations else title


def display_run_title(title: str) -> str:
    role, divider, location = title.rpartition(" in ")
    return run_title(role, location.split(", ")) if divider else run_title(title, [])


class RunService:
    def __init__(self, store: RunStore, retrieval: RetrievalService):
        self.store = store
        self.retrieval = retrieval
        self._tasks: dict[UUID, asyncio.Task] = {}
        self._changed = asyncio.Condition()
        self._initialized = False

    async def prepare(self) -> None:
        async with self._changed:
            if not self._initialized:
                await asyncio.to_thread(self.store.initialize)
                self._initialized = True

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def list_runs(self) -> list[dict]:
        return await asyncio.to_thread(self.store.all)

    async def get(self, run_id: UUID) -> dict:
        return await asyncio.to_thread(self.store.get, run_id)

    async def start(self, intake: StartRetrieval) -> UUID:
        run_id = uuid4()
        locations = [place.name for place in intake.places] or ([intake.location] if intake.location else [])
        description = " · ".join(value for value in (intake.seniority, intake.work_arrangement, intake.request) if value)
        await asyncio.to_thread(
            self.store.create, run_id, intake.model_dump(mode="json", by_alias=True),
            run_title(intake.role, locations), description or None,
        )
        self._launch(run_id, intake)
        return run_id

    async def answer(self, run_id: UUID, response: ClarificationAnswer) -> None:
        row = await self.get(run_id)
        if row["status"] != "awaiting_answer":
            raise RunConflict("This run is not waiting for an answer.")
        events = await asyncio.to_thread(self.store.after, run_id, 0)
        payload = next((event.payload for event in reversed(events) if event.event == "questions"), {})
        fields = [ClarificationField.model_validate(field) for field in payload.get("fields", [])]
        clarification_value(response, fields)
        self._launch(run_id, AnswerQuestions(threadId=run_id, **response.model_dump()))

    async def more(self, run_id: UUID) -> None:
        row = await self.get(run_id)
        events = await asyncio.to_thread(self.store.after, run_id, 0)
        last_outcome = next((event.payload for event in reversed(events) if event.event == "end"), {})
        if row["status"] != "completed" or not last_outcome.get("hasMore"):
            raise RunConflict("There are no further pages available for this run.")
        self._launch(run_id, LoadMore(threadId=run_id, loadMore=True))

    def _launch(self, run_id: UUID, request: RetrievalRequest) -> None:
        if run_id in self._tasks:
            raise RunConflict("This run already has an active action.")
        self._tasks[run_id] = asyncio.create_task(self._work(run_id, request))

    async def _append(self, run_id: UUID, event: str, payload: dict, **fields: Any) -> None:
        if event == "activity":
            payload = {**payload, "at": datetime.now(timezone.utc).isoformat()}
        async with self._changed:
            await asyncio.to_thread(self.store.append, run_id, event, payload, **fields)
            self._changed.notify_all()

    async def _activity(self, run_id: UUID, phase: str, message: str) -> None:
        await self._append(run_id, "activity", {"phase": phase, "message": message}, status=phase)

    async def _work(self, run_id: UUID, request: RetrievalRequest) -> None:
        try:
            await self._activity(run_id, "planning", "Planning the search.")
            outcome: dict = {}
            waiting = False
            row = await self.get(run_id)
            intake = StartRetrieval.model_validate(row["intake"])
            async for event, payload in self.retrieval.stream(request, new_thread_id=str(run_id)):
                if event == "market":
                    title = run_title(
                        intake.role or payload["keywords"],
                        [place.name for place in intake.places] or payload["locations"],
                    )
                    await self._append(run_id, "market", {"title": title}, title=title)
                else:
                    await self._append(run_id, event, payload, status=payload["phase"] if event == "activity" else None)
                if event == "questions":
                    waiting = True
                elif event == "end":
                    outcome = payload
            if waiting:
                await self._activity(run_id, "awaiting_answer", "Waiting for your answer.")
                return
            if outcome.get("status") == "empty" and not outcome.get("canBroaden"):
                await self._activity(run_id, "completed", "No postings matched the search.")
                return
            if outcome.get("status") not in {"retrieved", "empty"}:
                await self._activity(run_id, "failed", outcome.get("message") or "The search could not be completed.")
                return
            await self._analyse_and_expand(run_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.error("Run %s stopped unexpectedly (%s)", run_id, type(error).__name__)
            try:
                await self._activity(run_id, "failed", "The run stopped unexpectedly.")
            except psycopg.Error:
                logger.error("Could not persist failure for run %s", run_id)
        finally:
            async with self._changed:
                self._tasks.pop(run_id, None)
                self._changed.notify_all()

    async def _analyse_and_expand(self, run_id: UUID) -> None:
        while True:
            await self._activity(run_id, "analysing", "Reading the retrieved postings.")
            report = None
            outcome: dict = {}
            async for event, payload in self.retrieval.stream(AnalyseRetrieval(threadId=run_id, analyse=True)):
                if event == "analysis":
                    report = payload
                elif event == "end":
                    outcome = payload
                elif event == "activity":
                    await self._append(run_id, event, payload, status=payload["phase"])
                elif event in {"skill", "skills"}:
                    await self._append(run_id, event, payload)

            if report is None or outcome.get("status") != "analysed":
                await self._append(run_id, "end", outcome)
                await self._activity(run_id, "failed", outcome.get("message") or "The brief could not be completed.")
                return
            reason = report.get("moreEvidenceReason")
            broader = report.get("broaderKeywords")
            next_request = None
            next_message = None
            if outcome.get("canBroaden") and broader:
                next_request = RerunRetrieval(threadId=run_id, rerun=True)
                next_message = f"Broadening the search to {broader}."
            elif outcome.get("hasMore") and reason:
                next_request = LoadMore(threadId=run_id, loadMore=True)
                next_message = reason
            if next_request is None:
                await self._append(run_id, "analysis", report)
                await self._append(run_id, "end", outcome)
                reviewed = report.get("reviewedPostingCount", report["postingCount"])
                message = "The market brief is ready."
                if reviewed < report["postingCount"]:
                    message = f"The brief covers {reviewed} of {report['postingCount']} retrieved postings."
                await self._activity(run_id, "completed", message)
                return

            await self._activity(run_id, "searching", next_message)
            async for event, payload in self.retrieval.stream(next_request):
                if event == "end":
                    outcome = payload
                elif event in {"activity", "job"}:
                    await self._append(run_id, event, payload, status=payload["phase"] if event == "activity" else None)
            if outcome.get("status") not in {"retrieved", "empty"}:
                # The reviewed sample remains usable even if an extra provider call fails.
                await self._append(run_id, "analysis", report)
                await self._append(run_id, "end", {**outcome, "hasMore": False})
                await self._activity(run_id, "completed", "The brief uses the previously retrieved postings.")
                return

    async def events(self, run_id: UUID, last_id: int) -> AsyncIterator[StoredEvent]:
        while True:
            async with self._changed:
                batch = await asyncio.to_thread(self.store.after, run_id, last_id)
                if not batch:
                    if run_id not in self._tasks and (await self.get(run_id))["status"] in TERMINAL:
                        return
                    await self._changed.wait()
                    continue
            for item in batch:
                last_id = item.id
                yield item

    async def jobs_through(self, run_id: UUID, event_id: int) -> dict[str, dict]:
        return await asyncio.to_thread(self.store.jobs_through, run_id, event_id)
