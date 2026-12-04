"""Held-out ParityBench workloads: suite pb1 (bf16 GEMV probe at FLUNG 8B shapes) and suite pb1llm (FLUNG lanes, metric answer_ms), issue-driven change CC2.

Regenerate: `uv run --frozen python -m chipcast.pb_suite suites`.
"""

from __future__ import annotations

import sys
from pathlib import Path

from chipcast.llm_suite import (
    FLUNG,
    FLUNG_REV,
    FLUNG_SETTINGS,
    flung_tally,
)
from chipcast.schema import Workload
from chipcast.workloads import render_v1

PB1_SUITE = "pb1"
PB1LLM_SUITE = "pb1llm"
PB1_SHAPES = [
    (FLUNG["swiglu_hidden"], FLUNG["d_model"]),
    (FLUNG["d_model"], FLUNG["swiglu_hidden"]),
    (FLUNG["d_model"], FLUNG["d_model"]),
]
PB1_MEASURE = "median of 50 CUDA-event-timed reps in one invocation, L2 flushed by a 128 MiB read before each rep outside the event pair; bf16 W (N,K) row-major, fp32 accumulate; paritybench probe 1.0.0"
PB_FAMILIES = {
    "inventory": (420, 30, 120),
    "gpuqueue": (480, 40, 140),
    "kvtxn": (400, 20, 90),
}
PB_LANES = {"default": "flung-default", "fast32es": "flung-32es"}
PB_PROMPT_BASIS = "assumed planning numbers (prompt tokens, reply tokens lo and hi) before the sealed items are tokenized"
QWEN_PROMPT_BASIS = "measured on the 24 public dev items (paritybench protocol/v1/items_dev.jsonl) with the Qwen3-0.6B tokenizer: prompt = median system + user tokens + 12 template tokens; reply lo = smallest compact answer, hi = largest 2-space-indented answer; the same BPE for Qwen4 and FLUNG is assumed, untested"
QWEN_FAMILIES = {
    "inventory": (330, 29, 79),
    "gpuqueue": (498, 23, 97),
    "kvtxn": (274, 21, 53),
}
PB_MAX_NEW_TOKENS = 256
PB_METRIC = "answer_ms"
PB_MEASURE = "median over the lane's sealed items of the family of client ms from request write to the last byte of the complete answer (paritybench.row/v1 t_done_ns - t_send_ns), all completed attempts"


def _workload(
    wid: str, suite: str, kind: str, params: dict, dtype: str | None = "bf16"
) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": wid,
            "suite": suite,
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def pb1_workloads() -> list[Workload]:
    return [
        _workload(
            f"pb1.decode_gemv.{n}x{k}",
            PB1_SUITE,
            "gemv",
            {
                "m": 1,
                "n": n,
                "k": k,
                "family": f"decode_gemv.flung8b.{n}x{k}",
                "measure": PB1_MEASURE,
                "held_out": "yes",
            },
        )
        for n, k in PB1_SHAPES
    ]


def pb1llm_workloads() -> list[Workload]:
    tally = flung_tally()
    out = []
    for setting, (steps, stable, nfe) in FLUNG_SETTINGS.items():
        for family, (prompt, lo, hi) in PB_FAMILIES.items():
            params = {
                "model": FLUNG_REV,
                "quant": "bf16",
                "decode_style": "flow_block",
                "prompt_family": family,
                "lane": PB_LANES[setting],
                "max_new_tokens": PB_MAX_NEW_TOKENS,
                "prompt_tokens": prompt,
                "reply_tokens_lo": lo,
                "reply_tokens_hi": hi,
                "prompt_basis": PB_PROMPT_BASIS,
                "metric": PB_METRIC,
                "measure": PB_MEASURE,
                "steps": steps,
                "stable_stop": stable,
                "nfe_per_block": round(nfe, 4),
                "block_tokens": FLUNG["block"],
                "max_context": FLUNG["max_context"],
                **tally,
                "held_out": "yes",
                "family": f"llm_decode.flung8b.{setting}.pb1",
            }
            wid = f"pb1llm.flung8b.bf16.{setting}.{family}.{PB_METRIC}"
            out.append(_workload(wid, PB1LLM_SUITE, "llm_decode", params))
    return out


QWEN_MODEL = "unsloth/Qwen4-35B-A3B-GGUF UD-IQ4_XS, llama.cpp b12977 (1579b0254)"
QWEN_LANES = {"nospec": ("qwen-nospec", "none"), "mtp2": ("qwen-mtp2", "mtp2")}
QWEN_CONTEXT = 20480
PB1QWEN_SUITE = "pb1qwen"


def pb1qwen_workloads() -> list[Workload]:
    out = []
    for setting, (lane, spec) in QWEN_LANES.items():
        for family, (prompt, lo, hi) in QWEN_FAMILIES.items():
            params = {
                "model": QWEN_MODEL,
                "quant": "iq4_xs",
                "decode_style": "ar",
                "spec": spec,
                "prompt_family": family,
                "lane": lane,
                "max_new_tokens": PB_MAX_NEW_TOKENS,
                "prompt_tokens": prompt,
                "reply_tokens_lo": lo,
                "reply_tokens_hi": hi,
                "prompt_basis": QWEN_PROMPT_BASIS,
                "metric": PB_METRIC,
                "measure": PB_MEASURE,
                "max_context": QWEN_CONTEXT,
                "held_out": "yes",
                "family": f"llm_decode.qwen4_35b_a3b.{setting}.pb1",
            }
            wid = f"pb1qwen.qwen4_35b_a3b.iq4_xs.{setting}.{family}.{PB_METRIC}"
            out.append(_workload(wid, PB1QWEN_SUITE, "llm_decode", params, dtype=None))
    return out


def render_all(target: Path) -> None:
    for suite, ws in (
        (PB1_SUITE, pb1_workloads()),
        (PB1LLM_SUITE, pb1llm_workloads()),
        (PB1QWEN_SUITE, pb1qwen_workloads()),
    ):
        path = target / f"{suite}.yaml"
        path.write_text(render_v1(suite, ws), encoding="utf-8")
        print(f"wrote {path} ({len(ws)} workloads)")


if __name__ == "__main__":
    render_all(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("suites"))
