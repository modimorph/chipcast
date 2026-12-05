"""Held-out ParityBench workloads: suite pb1 (bf16 GEMV probe at FLUNG 8B shapes), suites pb1llm and pb1qwen (protocol v1 lanes, CC2 and CC4) and suites pb2llm and pb2qwen (protocol v2 lanes, issue #97), metric answer_ms.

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


def _flung_rows(
    suite: str,
    families: dict[str, tuple[int, int, int]],
    budget: int,
    basis: str,
    measure: str,
    tag: str,
) -> list[Workload]:
    tally = flung_tally()
    out = []
    for setting, (steps, stable, nfe) in FLUNG_SETTINGS.items():
        for family, (prompt, lo, hi) in families.items():
            params = {
                "model": FLUNG_REV,
                "quant": "bf16",
                "decode_style": "flow_block",
                "prompt_family": family,
                "lane": PB_LANES[setting],
                "max_new_tokens": budget,
                "prompt_tokens": prompt,
                "reply_tokens_lo": lo,
                "reply_tokens_hi": hi,
                "prompt_basis": basis,
                "metric": PB_METRIC,
                "measure": measure,
                "steps": steps,
                "stable_stop": stable,
                "nfe_per_block": round(nfe, 4),
                "block_tokens": FLUNG["block"],
                "max_context": FLUNG["max_context"],
                **tally,
                "held_out": "yes",
                "family": f"llm_decode.flung8b.{setting}.{tag}",
            }
            wid = f"{suite}.flung8b.bf16.{setting}.{family}.{PB_METRIC}"
            out.append(_workload(wid, suite, "llm_decode", params))
    return out


def pb1llm_workloads() -> list[Workload]:
    return _flung_rows(
        PB1LLM_SUITE,
        PB_FAMILIES,
        PB_MAX_NEW_TOKENS,
        PB_PROMPT_BASIS,
        PB_MEASURE,
        "pb1",
    )


QWEN_MODEL = "unsloth/Qwen4-35B-A3B-GGUF UD-IQ4_XS, llama.cpp b12977 (1579b0254)"
QWEN_LANES = {"nospec": ("qwen-nospec", "none"), "mtp2": ("qwen-mtp2", "mtp2")}
QWEN_CONTEXT = 20480
PB1QWEN_SUITE = "pb1qwen"


def _qwen_rows(
    suite: str,
    families: dict[str, tuple[int, int, int]],
    budget: int,
    basis: str,
    measure: str,
    tag: str,
) -> list[Workload]:
    out = []
    for setting, (lane, spec) in QWEN_LANES.items():
        for family, (prompt, lo, hi) in families.items():
            params = {
                "model": QWEN_MODEL,
                "quant": "iq4_xs",
                "decode_style": "ar",
                "spec": spec,
                "prompt_family": family,
                "lane": lane,
                "max_new_tokens": budget,
                "prompt_tokens": prompt,
                "reply_tokens_lo": lo,
                "reply_tokens_hi": hi,
                "prompt_basis": basis,
                "metric": PB_METRIC,
                "measure": measure,
                "max_context": QWEN_CONTEXT,
                "held_out": "yes",
                "family": f"llm_decode.qwen4_35b_a3b.{setting}.{tag}",
            }
            wid = f"{suite}.qwen4_35b_a3b.iq4_xs.{setting}.{family}.{PB_METRIC}"
            out.append(_workload(wid, suite, "llm_decode", params, dtype=None))
    return out


def pb1qwen_workloads() -> list[Workload]:
    return _qwen_rows(
        PB1QWEN_SUITE,
        QWEN_FAMILIES,
        PB_MAX_NEW_TOKENS,
        QWEN_PROMPT_BASIS,
        PB_MEASURE,
        "pb1",
    )


PB2QWEN_SUITE = "pb2qwen"
PB2LLM_SUITE = "pb2llm"
PB2_MAX_NEW_TOKENS = 1024
PB2_INSTRUCTION_TOKENS = 18
PB2_LINE_TOKENS_PER_OP = 12
PB2_WORK_TOKENS_PER_OP = 28.4
PB2_DEV_OPS = {"inventory": (8, 11), "gpuqueue": (6, 10), "kvtxn": (8, 12)}
PB2_MEASURE = "median over the lane's sealed items of the family of client ms from request write to the last byte of the complete answer (paritybench protocol/v2 attempt row t_done_ns - t_send_ns), all completed attempts"
PB2_PROMPT_BASIS = (
    "measured on the 24 public dev items (paritybench protocol/v2/items_dev.jsonl, "
    "byte-identical to v1) with the Qwen3-0.6B tokenizer, as in pb1qwen: prompt = v1 median "
    "system + user tokens + 12 template tokens + 18 tokens of the v2 answer instruction "
    "(protocol/v2/prompt.json; +18 on all 24 items; FLUNG's own tokenizer.json gives the same "
    "counts); reply lo = 12 tokens x the family's minimum dev op count + the smallest compact "
    "answer; reply hi = 28.4 tokens (median v1 working tokens per operation, "
    "protocol/v2/DIAGNOSIS.md) x the family's maximum dev op count + the largest "
    "2-space-indented answer, capped at 1024; dev op counts inventory 8-11, gpuqueue 6-10, "
    "kvtxn 8-12; the same counts for the Qwen4 tokenizer are assumed, untested"
)


def pb2_family_tokens(family: str) -> tuple[int, int, int]:
    prompt, compact, indented = QWEN_FAMILIES[family]
    ops_min, ops_max = PB2_DEV_OPS[family]
    lo = PB2_LINE_TOKENS_PER_OP * ops_min + compact
    hi = round(PB2_WORK_TOKENS_PER_OP * ops_max + indented)
    return prompt + PB2_INSTRUCTION_TOKENS, lo, min(PB2_MAX_NEW_TOKENS, hi)


PB2_FAMILIES = {family: pb2_family_tokens(family) for family in QWEN_FAMILIES}


def pb2qwen_workloads() -> list[Workload]:
    return _qwen_rows(
        PB2QWEN_SUITE,
        PB2_FAMILIES,
        PB2_MAX_NEW_TOKENS,
        PB2_PROMPT_BASIS,
        PB2_MEASURE,
        "pb2",
    )


def pb2llm_workloads() -> list[Workload]:
    return _flung_rows(
        PB2LLM_SUITE,
        PB2_FAMILIES,
        PB2_MAX_NEW_TOKENS,
        PB2_PROMPT_BASIS,
        PB2_MEASURE,
        "pb2",
    )


def render_all(target: Path) -> None:
    for suite, ws in (
        (PB1_SUITE, pb1_workloads()),
        (PB1LLM_SUITE, pb1llm_workloads()),
        (PB1QWEN_SUITE, pb1qwen_workloads()),
        (PB2QWEN_SUITE, pb2qwen_workloads()),
        (PB2LLM_SUITE, pb2llm_workloads()),
    ):
        path = target / f"{suite}.yaml"
        path.write_text(render_v1(suite, ws), encoding="utf-8")
        print(f"wrote {path} ({len(ws)} workloads)")


if __name__ == "__main__":
    render_all(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("suites"))
