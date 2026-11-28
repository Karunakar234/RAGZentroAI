"""Token estimation and cost calculation.

Rules (so measured and estimated numbers are never confused):
- Token counts reported by the provider are *measured*.
- When a provider reports nothing, tokens are *estimated* at ~4 characters per token.
- Cost is computed only from prices the user configured for that provider (USD per 1M tokens).
  Local providers cost 0. Unknown price -> cost is None ("unknown"), never a guess.
"""

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ai_engine.llm.types import ChatMessage, Usage

CHARS_PER_TOKEN = 4
PER_MESSAGE_OVERHEAD = 4  # role/formatting tokens, rough


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN) if text else 0


def estimate_prompt_tokens(messages: list[ChatMessage]) -> int:
    return sum(estimate_tokens(m.content) + PER_MESSAGE_OVERHEAD for m in messages)


def usage_or_estimate(reported: Usage | None, messages: list[ChatMessage], completion: str) -> Usage:
    if reported is not None:
        return reported
    return Usage(estimate_prompt_tokens(messages), estimate_tokens(completion), estimated=True)


@dataclass(frozen=True)
class Price:
    input_per_mtok: Decimal
    output_per_mtok: Decimal


def price_for(pricing: dict[str, Any], model_name: str) -> Price | None:
    """Look up a user-configured price. Malformed entries are treated as unknown."""
    entry = pricing.get(model_name)
    if not isinstance(entry, dict):
        return None
    try:
        p = Price(Decimal(str(entry["input"])), Decimal(str(entry["output"])))
    except (KeyError, ArithmeticError, ValueError):
        return None
    if p.input_per_mtok < 0 or p.output_per_mtok < 0:
        return None
    return p


def cost_usd(usage: Usage, price: Price | None) -> Decimal | None:
    if price is None:
        return None
    million = Decimal(1_000_000)
    return (
        Decimal(usage.prompt_tokens) * price.input_per_mtok
        + Decimal(usage.completion_tokens) * price.output_per_mtok
    ) / million


FREE = Price(Decimal(0), Decimal(0))
