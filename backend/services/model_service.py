"""Configure the existing Azure investigation model for tool-selected search."""

import os
from urllib.parse import urlsplit

from langchain_openai import ChatOpenAI
from pydantic import SecretStr


def configured_search_model() -> ChatOpenAI | None:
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

    return ChatOpenAI(
        model=deployment,
        base_url=base_url,
        api_key=SecretStr(api_key),
        use_responses_api=True,
        store=False,
    )
