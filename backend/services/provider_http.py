"""JSON transport shared by credentialed job search providers."""

import asyncio
import json
from http import HTTPStatus
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, urlsplit

from backend.services.job_source import JobSourceError, JobSourceUnavailable
from backend.services.trace_service import trace_event


async def post_json(
    provider: str,
    host: str,
    path: str,
    payload: dict,
    *,
    secret: str,
    trace_path: str | None = None,
    authenticated: bool = False,
) -> object:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if authenticated:
        headers["Authorization"] = f"Bearer {secret}"
    await trace_event(f"{provider}.request", {
        "method": "POST",
        "url": f"https://{host}{trace_path or path}",
        "body": payload,
    })
    try:
        status, response_headers, body = await asyncio.to_thread(
            _post, host, path, headers, json.dumps(payload).encode(),
        )
    except (HTTPException, OSError, ValueError) as error:
        await trace_event(f"{provider}.error", {"type": type(error).__name__})
        raise JobSourceError(f"{provider.capitalize()} could not be reached.") from None

    safe_body = body
    safe_headers = dict(response_headers)
    for value in {secret, quote(secret, safe="")} - {""}:
        safe_body = safe_body.replace(value.encode(), b"[REDACTED]")
        safe_headers = {name: header.replace(value, "[REDACTED]") for name, header in safe_headers.items()}
    await trace_event(f"{provider}.response", {"status": status, "headers": safe_headers, "body": safe_body})

    name = provider.capitalize()
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        raise JobSourceUnavailable(f"{name} reports a rate or quota limit.")
    if status == HTTPStatus.PAYMENT_REQUIRED:
        raise JobSourceUnavailable(f"{name} reports a billing or spending limit.")
    if status in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
        raise JobSourceUnavailable(f"{name} rejected the configured credentials or access.")
    if status not in {HTTPStatus.OK, HTTPStatus.CREATED}:
        raise JobSourceError(f"{name} returned HTTP {status}.")
    try:
        return json.loads(safe_body)
    except ValueError:
        raise JobSourceError(f"{name} returned invalid JSON.") from None


def _post(host: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, list[tuple[str, str]], bytes]:
    connection = HTTPSConnection(host)
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.getheaders(), response.read()
    finally:
        connection.close()


def text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip() or None


def link(value: object) -> str | None:
    if url := text(value):
        try:
            parsed = urlsplit(url)
            if (
                parsed.scheme in {"https", "http"} and parsed.hostname
                and parsed.username is None and parsed.password is None
            ):
                return url
        except ValueError:
            pass
    return None
