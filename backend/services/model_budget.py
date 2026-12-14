"""Track model cost for a live run at the published GPT-5 reference price."""

import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

import tiktoken
from langchain_core.utils.function_calling import convert_to_openai_tool

from backend.config import (
    ANALYSIS_CONTEXT_SHARE_PERCENT, GPT5_OUTPUT_TOKENS, GPT5_REFERENCE_INPUT_USD,
    GPT5_REFERENCE_OUTPUT_USD, GPT5_REFERENCE_RUN_USD, GPT5_FINAL_PASS_USD,
)

REVIEW_ALLOWANCE_USD = GPT5_REFERENCE_RUN_USD - GPT5_FINAL_PASS_USD


class ModelBudgetExhausted(ValueError):
    pass


@dataclass
class ModelBudget:
    estimated_usd: float = 0.0
    exhausted: bool = False
    reserved_usd: float = 0.0

    def available_output_tokens(self, input_tokens: int, *, final_pass: bool = False) -> int:
        ceiling = GPT5_REFERENCE_RUN_USD if final_pass else REVIEW_ALLOWANCE_USD
        remaining = ceiling - self.estimated_usd - self.reserved_usd
        input_cost = input_tokens * GPT5_REFERENCE_INPUT_USD / 1_000_000
        return int((remaining - input_cost) * 1_000_000 / GPT5_REFERENCE_OUTPUT_USD)

    def charge(self, input_tokens: int, output_tokens: int) -> None:
        self.estimated_usd += (input_tokens * GPT5_REFERENCE_INPUT_USD + output_tokens * GPT5_REFERENCE_OUTPUT_USD) / 1_000_000
        self.exhausted = self.estimated_usd >= REVIEW_ALLOWANCE_USD


run_model_budget: ContextVar[ModelBudget | None] = ContextVar("run_model_budget", default=None)


def uses_gpt5_reference_budget(model) -> bool:
    name = getattr(model, "model_name", "")
    return name == "gpt-5" or name.startswith("gpt-5-202")


def prepare_model_call(
    model, tools, messages, *, estimated_input: int | None = None,
    reasoning_effort: Literal["minimal", "low"] | None = None,
    output_allowance: int | None = None,
    final_pass: bool = False,
):
    options = {}
    reservation = 0.0
    budget = run_model_budget.get()
    is_gpt5 = uses_gpt5_reference_budget(model)
    if is_gpt5 and reasoning_effort is not None:
        options["reasoning"] = {"effort": reasoning_effort}
    if budget is not None and is_gpt5:
        if estimated_input is None:
            tokenizer = tiktoken.encoding_for_model("gpt-5")
            schema = [convert_to_openai_tool(tool, strict=True) for tool in tools]
            estimated_input = len(tokenizer.encode_ordinary(json.dumps([schema, messages], ensure_ascii=False)))
        max_output = min(GPT5_OUTPUT_TOKENS, budget.available_output_tokens(estimated_input, final_pass=final_pass))
        if max_output <= 0:
            if not budget.reserved_usd:
                budget.exhausted = True
            raise ModelBudgetExhausted("The estimated model spend reached the run allowance.")
        # Only set an explicit limit near the spend boundary. Azure can count the
        # requested maximum toward rate limits even when the actual reply is short.
        expected_output = estimated_input * (100 - ANALYSIS_CONTEXT_SHARE_PERCENT) // ANALYSIS_CONTEXT_SHARE_PERCENT
        if output_allowance is not None or final_pass:
            if output_allowance is not None:
                max_output = min(max_output, output_allowance)
            options["max_completion_tokens"] = max_output
            reservation = (estimated_input * GPT5_REFERENCE_INPUT_USD + max_output * GPT5_REFERENCE_OUTPUT_USD) / 1_000_000
        elif max_output <= expected_output:
            options["max_completion_tokens"] = max_output
    else:
        budget = None

    def record(response=None, *, rejected: bool = False) -> None:
        if budget is not None:
            usage = getattr(response, "usage_metadata", None) or {}
            budget.reserved_usd = max(0.0, budget.reserved_usd - reservation)
            if not rejected:
                # When transport fails after dispatch without usage, conservatively
                # account for the concurrent request's full reserved amount.
                fallback_output = options["max_completion_tokens"] if reservation and response is None else 0
                budget.charge(usage.get("input_tokens", estimated_input), usage.get("output_tokens", fallback_output))

    bound = model.bind_tools(tools, tool_choice="required", strict=True, parallel_tool_calls=False, **options)
    if budget is not None:
        budget.reserved_usd += reservation
    return bound, record
