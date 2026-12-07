"""Shared token accounting, cost calculation, and Intelligence-per-Dollar helpers.

Used by every benchmark suite in `watchman-benchmarks` so baseline and Watchman
measurements use identical tokenization, pricing, and aggregation rules.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PRICING_PATH = ROOT / "baselines" / "pricing.json"

_TIKTOKEN_ENC = None
_TOKENIZER_NAME = "deterministic_bpe_approx"

try:
    import tiktoken  # type: ignore

    _TIKTOKEN_ENC = tiktoken.get_encoding("cl100k_base")
    _TOKENIZER_NAME = "tiktoken:cl100k_base"
except Exception:
    _TIKTOKEN_ENC = None


def tokenizer_name() -> str:
    return _TOKENIZER_NAME


def count_tokens(text: str) -> int:
    """Count tokens using tiktoken cl100k_base if installed, else calibrated BPE estimate."""
    if not text:
        return 0
    if _TIKTOKEN_ENC is not None:
        return len(_TIKTOKEN_ENC.encode(text))
    # Calibrated against cl100k_base on JSON schemas and source code (~3.7 chars/tok + structural punctuation).
    chars = len(text)
    punct = sum(1 for c in text if c in '{}[]":,;()<>=/\\')
    return max(1, math.ceil((chars + punct * 0.45) / 3.85))


def load_pricing() -> dict[str, Any]:
    with PRICING_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
    pricing: dict[str, Any] | None = None,
) -> float:
    table = (pricing or load_pricing())["models"]
    if model not in table:
        raise KeyError(f"Unknown model `{model}` in baselines/pricing.json")
    row = table[model]
    billable_uncached = max(0, input_tokens - cached_input_tokens)
    cost = (
        (billable_uncached / 1_000_000.0) * float(row["input"])
        + (cached_input_tokens / 1_000_000.0) * float(row["cached_input"])
        + (output_tokens / 1_000_000.0) * float(row["output"])
    )
    return round(cost, 6)


def intelligence_per_dollar(success_rate_pct: float, cost_per_successful_task_usd: float) -> float:
    """Primary Watchman composite metric: PassRate (%) / Mean Cost per Successful Task (USD)."""
    if cost_per_successful_task_usd <= 0.0:
        return 0.0
    return round(success_rate_pct / cost_per_successful_task_usd, 2)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 3)
