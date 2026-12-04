"""Candidate `decode_budget` (issue #88): tok/s and time to first block of an `llm_decode` workload from bytes per forward over the card's spec bandwidth, host launches, sampler bytes and forwards per block, with an 80% interval from a seeded Monte Carlo over the priors below.

Priors come from other 4090 workloads in run rtx4090-20261118a (M=128 GEMMs 76-84% and the lm-head GEMM 89% of spec bandwidth, copy 91%, launch.empty 8.2 us) and from reading the FLUNG code; none is a FLUNG measurement.
"""

from __future__ import annotations

import math
import random
import statistics

from chipcast.predictors.ar_decode import (
    AR_DRAWS,
    AR_SEED,
    ITEMS_PER_FAMILY,
    simulate_ar,
)
from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import quantile
from chipcast.predictors.spec_roofline import abstain, card_number
from chipcast.schema import Workload

DRAWS = 4000
SEED = 20261205
PROMPTS_PER_CLASS = 4
PRIORS = {
    "eta_gemm": (0.74, 0.86),
    "eta_head": (0.85, 0.92),
    "eta_stream": (0.80, 0.92),
    "gpu_us_per_op": (1.5, 3.0),
    "host_us_per_op": (7.0, 14.0),
    "overlap_loss": (0.0, 0.25),
    "sort_ms": (1.5, 4.5),
}
METRIC_INDEX = {"tok_s": 0, "ttft_ms": 1, "answer_ms": 2}
NFE_SHIFT_SIGMA = 0.2
NFE_PROMPT_SIGMA = 0.1


def num(w: Workload, key: str) -> float:
    v = w.params.get(key)
    if isinstance(v, bool) or not isinstance(v, int | float) or v < 0:
        raise ValueError(f"{w.workload_id}: param {key!r} is missing or not a number")
    return float(v)


def forward_ms(w: Workload, d: dict[str, float], bw: float, ctx: float) -> float:
    gbs = bw * 1e9
    ops = num(w, "ops_per_forward")
    gpu = (
        1e3
        * (
            num(w, "weight_bytes") / (gbs * d["eta_gemm"])
            + num(w, "head_bytes") / (gbs * d["eta_head"])
            + num(w, "kv_bytes_per_token") * ctx / (gbs * d["eta_stream"])
        )
        + ops * d["gpu_us_per_op"] * 1e-3
    )
    host = ops * d["host_us_per_op"] * 1e-3
    return max(gpu, host) + d["overlap_loss"] * min(gpu, host)


def sampler_ms(w: Workload, d: dict[str, float], bw: float) -> float:
    return 1e3 * num(w, "sampler_bytes") / (bw * 1e9 * d["eta_stream"]) + d["sort_ms"]


def one_prompt(
    w: Workload, d: dict[str, float], bw: float, nfe_per_block: float, reply: float
) -> tuple[float, float]:
    tok_s, ttft, _ = one_prompt_timed(w, d, bw, nfe_per_block, reply)
    return tok_s, ttft


def one_prompt_timed(
    w: Workload, d: dict[str, float], bw: float, nfe_per_block: float, reply: float
) -> tuple[float, float, float]:
    block, budget = int(num(w, "block_tokens")), int(num(w, "max_new_tokens"))
    prompt = int(num(w, "prompt_tokens"))
    n = max(1, min(int(reply), budget))
    full = math.ceil(budget / block)
    blocks = full if reply >= budget else min(full, n // block + 1)
    base = prompt + (-prompt % block)
    step = sampler_ms(w, d, bw)
    t = math.ceil(prompt / block) * forward_ms(w, d, bw, prompt / 2)
    ttft = 0.0
    for b in range(blocks):
        fwd = forward_ms(w, d, bw, base + b * block)
        t += nfe_per_block * (fwd + step)
        if b == 0:
            ttft = t
        if b < blocks - 1:
            t += fwd
    return n / (t / 1e3), ttft, t


def simulate(w: Workload, bw: float) -> list[float]:
    rng = random.Random(SEED)
    steps, floor = num(w, "steps"), num(w, "stable_stop") + 1
    lo, hi = num(w, "reply_tokens_lo"), num(w, "reply_tokens_hi")
    pick = METRIC_INDEX.get(str(w.params.get("metric")), 1)
    out = []
    for _ in range(DRAWS):
        d = {k: rng.uniform(a, b) for k, (a, b) in PRIORS.items()}
        shift = math.exp(rng.gauss(0.0, NFE_SHIFT_SIGMA))
        vals = []
        for _ in range(PROMPTS_PER_CLASS):
            jitter = math.exp(rng.gauss(0.0, NFE_PROMPT_SIGMA))
            nfe = min(steps, max(floor, num(w, "nfe_per_block") * shift * jitter))
            vals.append(one_prompt_timed(w, d, bw, nfe, rng.uniform(lo, hi))[pick])
        out.append(statistics.median(vals))
    return sorted(out)


class DecodeBudget:
    name = "decode_budget"
    tier = "candidate"

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        w = ctx.workload
        if w.kind != "llm_decode":
            return None, abstain(self.name, ctx, f"{w.kind} is not llm_decode")
        style = w.params.get("decode_style")
        if style == "ar":
            return self._predict_ar(ctx)
        if style != "flow_block":
            why = f"decode_style {style!r}: only flow_block has a byte and launch tally in suite llm1"
            return None, abstain(self.name, ctx, why)
        try:
            need = num(w, "prompt_tokens") + num(w, "max_new_tokens")
            if need > num(w, "max_context"):
                why = f"prompt plus reply budget {need:.0f} tokens is over the {num(w, 'max_context'):.0f}-token context"
                return None, abstain(self.name, ctx, why, "context")
            vals = simulate(w, card_number(ctx.dst_card, "bw"))
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        point = quantile(vals, 0.5)
        low, high = quantile(vals, 0.1), quantile(vals, 0.9)
        note = f"Monte Carlo {DRAWS} draws, seed {SEED}, median of {PROMPTS_PER_CLASS} prompts"
        return Estimate(point, low, high, "assumed", notes=(note,)), None

    def _predict_ar(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        w = ctx.workload
        if w.params.get("metric") != "answer_ms":
            why = f"metric {w.params.get('metric')!r}: the AR branch predicts answer_ms only"
            return None, abstain(self.name, ctx, why)
        try:
            prompt, budget = num(w, "prompt_tokens"), num(w, "max_new_tokens")
            if prompt + budget > num(w, "max_context"):
                why = f"prompt plus reply budget {prompt + budget:.0f} tokens is over the {num(w, 'max_context'):.0f}-token context"
                return None, abstain(self.name, ctx, why, "context")
            vals = simulate_ar(
                str(w.params.get("spec")),
                prompt,
                num(w, "reply_tokens_lo"),
                num(w, "reply_tokens_hi"),
                budget,
            )
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        point = quantile(vals, 0.5)
        low, high = quantile(vals, 0.1), quantile(vals, 0.9)
        note = f"AR Monte Carlo {AR_DRAWS} draws, seed {AR_SEED}, median of {ITEMS_PER_FAMILY} items; priors from qwen4-inference E1 rows"
        return Estimate(point, low, high, "assumed", notes=(note,)), None
