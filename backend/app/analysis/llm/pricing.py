"""Token usage and cost estimates for the cost cap (FSR ANA-014).

Providers report usage as ``prompt_tokens`` / ``completion_tokens`` (OpenAI style) or
``input_tokens`` / ``output_tokens``. If a provider omits usage, tokens are estimated
from text length (about 4 characters per token) and the record is marked ``estimated``,
so a missing field can never make a call look free.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

CHARS_PER_TOKEN = 4.0


def usage_tokens(usage: Optional[Dict[str, Any]]) -> Optional[Tuple[int, int]]:
    if not usage:
        return None
    pin = usage.get("prompt_tokens", usage.get("input_tokens"))
    pout = usage.get("completion_tokens", usage.get("output_tokens"))
    if not isinstance(pin, (int, float)) or not isinstance(pout, (int, float)):
        return None
    return max(int(pin), 0), max(int(pout), 0)


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def cost_usd(prompt_tokens: int, completion_tokens: int,
             price_input_per_mtok: float, price_output_per_mtok: float) -> float:
    return round((prompt_tokens * price_input_per_mtok
                  + completion_tokens * price_output_per_mtok) / 1_000_000.0, 6)
