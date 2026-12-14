"""Write redacted retrieval events to Postgres as they occur."""

import asyncio
import json
import logging
import os
import re
from collections.abc import Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from threading import Lock
from urllib.parse import quote, quote_plus, unquote_plus
from uuid import UUID, uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Json
from pydantic import BaseModel

logger = logging.getLogger(__name__)

_REDACTED = "[REDACTED]"
_SECRET_KEY = (
    r"(?:[a-z][\w-]*[-_])?(?:authorization|api[-_]?key|auth[-_]?token|"
    r"access[-_]?token|refresh[-_]?token|id[-_]?token|client[-_]?secret|"
    r"access[-_]?key|private[-_]?key|secret[-_]?key|password|passwd|cookie|secret|credentials?)"
    r"|token|key|set[-_]?cookie|database[-_]?url"
)
_SECRET_FIELD = re.compile(rf"(?:{_SECRET_KEY})", re.IGNORECASE)
_SECRET_ASSIGNMENT = re.compile(
    rf"(?P<name>(?<![\w-])(?:{_SECRET_KEY})\b['\"]?\s*[:=]\s*)"
    r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|(?:Bearer|Basic)\s+[^\s,;&#}\]]+|[^\s,;&#}\]]+)",
    re.IGNORECASE,
)
_HTTP_AUTH = re.compile(r"\b(Bearer|Basic) [A-Za-z0-9._~+/%=-]+", re.IGNORECASE)
_URL_USERINFO = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/@\s]+@", re.IGNORECASE)
_URL_QUERY_VALUE = re.compile(r"(?P<key>(?<=[?&])[^?#&=\s]+)=(?P<value>[^&#\s\"'<>]*)")

_active_run: ContextVar[tuple["TraceStore", UUID, UUID] | None] = ContextVar("active_trace", default=None)
extraction_batch_id: ContextVar[str | None] = ContextVar("extraction_batch_id", default=None)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS retrieval_trace_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL,
    thread_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    event text NOT NULL,
    payload json NOT NULL
)
"""


def _trace_body(content: bytes) -> object:
    """Keep provider data before the SDK or job parser normalizes it."""
    try:
        return json.loads(content)
    except (ValueError, UnicodeError):
        return content.decode("utf-8", errors="replace")


def _redact_query_value(match: re.Match[str]) -> str:
    key = match["key"]
    if _SECRET_FIELD.fullmatch(unquote_plus(key)):
        return f"{key}={_REDACTED}"
    return match[0]


def trace_is_active() -> bool:
    return _active_run.get() is not None


async def trace_event(event: str, payload: object) -> None:
    if active := _active_run.get():
        store, run_id, thread_id = active
        if (batch_id := extraction_batch_id.get()) and isinstance(payload, Mapping):
            payload = {**payload, "extractionBatchId": batch_id}
        await store.append(run_id, thread_id, event, payload)


class TraceStore:
    def __init__(self, database_url: str):
        self._database_url = database_url
        self._connection: psycopg.Connection | None = None
        self._lock = Lock()

        try:
            database_password = conninfo_to_dict(database_url).get("password", "")
        except psycopg.Error:
            database_password = ""
        secrets = [database_url, database_password]
        secrets.extend(os.getenv(name, "").strip() for name in (
            "AZURE_OPENAI_API_KEY", "OPENAI_API_KEY", "SERPAPI_API_KEY", "JOOBLE_API_KEY", "APIFY_API_TOKEN", "PGPASSWORD",
        ))
        literal_secrets = {
            variant for secret in secrets if secret
            for variant in (
                secret, quote(secret, safe=""), quote_plus(secret, safe=""),
                json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1],
            )
        }
        self._literal_secrets = sorted(literal_secrets, key=len, reverse=True)

    @asynccontextmanager
    async def run(self, thread_id: str, request: BaseModel, *, raw_request: object = None):
        token = _active_run.set((self, uuid4(), UUID(thread_id)))
        try:
            await trace_event("run.request", request if raw_request is None else raw_request)
            yield
        except (asyncio.CancelledError, GeneratorExit):
            await trace_event("run.interrupted", {})
            raise
        except Exception as error:
            await trace_event("run.error", error)
            raise
        finally:
            _active_run.reset(token)

    async def append(self, run_id: UUID, thread_id: UUID, event: str, payload: object) -> None:
        try:
            redacted = self._redact(payload)
            await asyncio.to_thread(self._insert, run_id, thread_id, event, redacted)
        except (psycopg.Error, TypeError, ValueError, RecursionError) as error:
            # A trace failure must not end an otherwise usable retrieval or expose its payload.
            logger.error("Could not record retrieval trace event %s (%s)", event, type(error).__name__)

    def _insert(self, run_id: UUID, thread_id: UUID, event: str, payload: object) -> None:
        with self._lock:
            if self._connection is None or self._connection.closed:
                connection = psycopg.connect(self._database_url, autocommit=True)
                try:
                    connection.execute(_SCHEMA)
                except psycopg.Error:
                    connection.close()
                    raise
                self._connection = connection
            self._connection.execute(
                "INSERT INTO retrieval_trace_events (run_id, thread_id, event, payload) VALUES (%s, %s, %s, %s)",
                (run_id, thread_id, event, Json(payload)),
            )

    def redact(self, value: object) -> object:
        return self._redact(value)

    def _redact(self, value: object) -> object:
        if isinstance(value, BaseModel):
            return self._redact(value.model_dump(mode="json", by_alias=True))
        if isinstance(value, Exception):
            return {"type": type(value).__name__, "message": self._redact(str(value))}
        if isinstance(value, Mapping):
            return {
                self._redact(str(key)): _REDACTED if _SECRET_FIELD.fullmatch(str(key)) else self._redact(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self._redact(item) for item in value]
        if isinstance(value, bytes):
            return self._redact(_trace_body(value))
        if isinstance(value, str):
            # PostgreSQL text and JSONB cannot represent a NUL character.
            value = value.replace("\x00", "")
            value = _URL_USERINFO.sub(r"\1[REDACTED]@", value)
            value = _SECRET_ASSIGNMENT.sub(r"\g<name>[REDACTED]", value)
            value = _HTTP_AUTH.sub(r"\1 [REDACTED]", value)
            value = _URL_QUERY_VALUE.sub(_redact_query_value, value)
            for secret in self._literal_secrets:
                value = value.replace(secret, _REDACTED)
            return value
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self._redact(str(value))
