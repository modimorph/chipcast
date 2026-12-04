"""Autoregressive branch of `decode_budget` (CC4): client time to a complete answer for a llama.cpp lane as first-token time (fixed part plus prefill per prompt token) plus decode ms per reply token plus a stream tail, with an 80% interval from a seeded Monte Carlo over priors measured on other prompts (qwen4-inference E1, 5 Dec 2026, 24 prompts per lane, never the ParityBench prompts)."""

from __future__ import annotations

import random
import statistics

AR_DRAWS = 4000
AR_SEED = 20261205
tier = "candidate"
ITEMS_PER_FAMILY = 16
AR_PRIORS: dict[str, dict[str, tuple[float, float]]] = {
    "none": {
        "ttft_base_ms": (103.7, 164.2),
        "prefill_ms_per_token": (0.1313, 0.1383),
        "decode_ms_per_token": (6.72, 7.46),
        "tail_ms": (0.0, 13.4),
    },
    "mtp2": {
        "ttft_base_ms": (118.3, 188.7),
        "prefill_ms_per_token": (0.1450, 0.1538),
        "decode_ms_per_token": (4.46, 5.77),
        "tail_ms": (0.0, 10.9),
    },
}


def answer_ms(d: dict[str, float], prompt_tokens: float, reply_tokens: float) -> float:
    return (
        d["ttft_base_ms"]
        + d["prefill_ms_per_token"] * prompt_tokens
        + max(0.0, reply_tokens - 1.0) * d["decode_ms_per_token"]
        + d["tail_ms"]
    )


def simulate_ar(
    spec: str, prompt_tokens: float, lo: float, hi: float, budget: float
) -> list[float]:
    if spec not in AR_PRIORS:
        raise ValueError(f"spec {spec!r} has no AR priors ({sorted(AR_PRIORS)})")
    if not 1 <= lo <= hi:
        raise ValueError(f"reply token range [{lo}, {hi}] is not valid")
    priors = AR_PRIORS[spec]
    rng = random.Random(AR_SEED)
    out = []
    for _ in range(AR_DRAWS):
        d = {k: rng.uniform(a, b) for k, (a, b) in priors.items()}
        vals = [
            answer_ms(d, prompt_tokens, min(budget, rng.uniform(lo, hi)))
            for _ in range(ITEMS_PER_FAMILY)
        ]
        out.append(statistics.median(vals))
    return sorted(out)
