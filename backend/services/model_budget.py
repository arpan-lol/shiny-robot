"""Track model cost for a live run at the published GPT-5 reference price."""

import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

import tiktoken
from langchain_core.utils.function_calling import convert_to_openai_tool

from backend.config import (
    ANALYSIS_CONTEXT_SHARE_PERCENT, GPT5_OUTPUT_TOKENS, GPT5_REFERENCE_INPUT_USD,
    GPT5_REFERENCE_OUTPUT_USD, GPT5_REFERENCE_RUN_USD,
)


class ModelBudgetExhausted(ValueError):
    pass


@dataclass
class ModelBudget:
    estimated_usd: float = 0.0
    exhausted: bool = False

    def charge(self, input_tokens: int, output_tokens: int) -> None:
        self.estimated_usd += (input_tokens * GPT5_REFERENCE_INPUT_USD + output_tokens * GPT5_REFERENCE_OUTPUT_USD) / 1_000_000
        self.exhausted = self.estimated_usd >= GPT5_REFERENCE_RUN_USD


run_model_budget: ContextVar[ModelBudget | None] = ContextVar("run_model_budget", default=None)


def prepare_model_call(
    model, tools, messages, *, estimated_input: int | None = None,
    reasoning_effort: Literal["minimal", "low"] | None = None,
):
    options = {}
    budget = run_model_budget.get()
    name = getattr(model, "model_name", "")
    is_gpt5 = name == "gpt-5" or name.startswith("gpt-5-202")
    if is_gpt5 and reasoning_effort is not None:
        options["reasoning"] = {"effort": reasoning_effort}
    if budget is not None and is_gpt5:
        if estimated_input is None:
            tokenizer = tiktoken.encoding_for_model("gpt-5")
            schema = [convert_to_openai_tool(tool, strict=True) for tool in tools]
            estimated_input = len(tokenizer.encode_ordinary(json.dumps([schema, messages], ensure_ascii=False)))
        remaining = GPT5_REFERENCE_RUN_USD - budget.estimated_usd - estimated_input * GPT5_REFERENCE_INPUT_USD / 1_000_000
        max_output = min(GPT5_OUTPUT_TOKENS, int(remaining * 1_000_000 / GPT5_REFERENCE_OUTPUT_USD))
        if max_output <= 0:
            budget.exhausted = True
            raise ModelBudgetExhausted("The estimated model spend reached the run allowance.")
        # Only set an explicit limit near the spend boundary. Azure can count the
        # requested maximum toward rate limits even when the actual reply is short.
        expected_output = estimated_input * (100 - ANALYSIS_CONTEXT_SHARE_PERCENT) // ANALYSIS_CONTEXT_SHARE_PERCENT
        if max_output <= expected_output:
            options["max_completion_tokens"] = max_output
    else:
        budget = None

    def record(response=None) -> None:
        if budget is not None:
            usage = getattr(response, "usage_metadata", None) or {}
            budget.charge(usage.get("input_tokens", estimated_input), usage.get("output_tokens", 0))

    bound = model.bind_tools(tools, tool_choice="required", strict=True, parallel_tool_calls=False, **options)
    return bound, record
