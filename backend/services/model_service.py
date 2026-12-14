"""Configure the existing Azure investigation model for tool-selected search."""

import os
from contextvars import ContextVar
from urllib.parse import urlsplit

from httpx2 import AsyncClient, Request, Response
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from openai import DefaultAsyncHttpxClient
from pydantic import SecretStr

from backend.services.trace_service import trace_event, trace_is_active


azure_response_headers: ContextVar[dict[str, str] | None] = ContextVar("azure_response_headers", default=None)


def without_transport_retries(model: BaseChatModel) -> BaseChatModel:
    if not isinstance(model, ChatOpenAI) or model.root_async_client is None:
        return model
    client = model.root_async_client.with_options(max_retries=0)
    return model.model_copy(update={"root_async_client": client, "async_client": client.chat.completions})


async def _trace_azure_request(request: Request) -> None:
    if trace_is_active():
        await trace_event("azure.request", {
            "method": request.method,
            "url": str(request.url),
            "headers": dict(request.headers),
            "body": await request.aread(),
        })


async def _trace_azure_response(response: Response) -> None:
    if (headers := azure_response_headers.get()) is not None:
        headers.clear()
        headers.update({
            name: response.headers[name]
            for name in (
                "retry-after", "retry-after-ms", "x-ratelimit-reset-tokens", "x-ratelimit-limit-tokens",
                "x-ratelimit-remaining-tokens", "x-ratelimit-remaining-requests",
            )
            if name in response.headers
        })
    if trace_is_active():
        await trace_event("azure.response", {
            "status": response.status_code,
            "headers": dict(response.headers),
            # Reading the whole SSE response here would prevent live delivery.
            "body": None if "text/event-stream" in response.headers.get("content-type", "") else await response.aread(),
        })


def configured_search_model(*, trace_enabled: bool = False) -> ChatOpenAI | None:
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT", "").strip()
    base_url = os.getenv("AZURE_OPENAI_BASE_URL", "").strip()
    api_key = os.getenv("AZURE_OPENAI_API_KEY", "").strip()
    if not all((deployment, base_url, api_key)):
        return None

    try:
        parsed = urlsplit(base_url)
    except ValueError:
        return None
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment or parsed.path.rstrip("/") != "/openai/v1"
    ):
        return None

    if trace_enabled:
        hooks = {"request": [_trace_azure_request], "response": [_trace_azure_response]}
        proxy = os.getenv("OPENAI_PROXY")
        # Match the existing LangChain client's timeout behavior for each path.
        client = (
            AsyncClient(proxy=proxy, event_hooks=hooks) if proxy
            else DefaultAsyncHttpxClient(timeout=None, event_hooks=hooks)
        )
        trace_options = {"http_async_client": client, "openai_proxy": ""}
    else:
        trace_options = {}

    return ChatOpenAI(
        model=deployment,
        base_url=base_url,
        api_key=SecretStr(api_key),
        use_responses_api=True,
        store=False,
        **trace_options,
    )
