"""Suite llm1: whole-model decode workloads (kind `llm_decode`) for FLUNG 8B BF16 on the real-24 prompt classes, with byte and launch tallies read from the model's config.json and code at HF revision 38e2406e (issue #88).

Regenerate: `uv run --frozen python -m chipcast.llm_suite suites/llm1.yaml`.
"""

from __future__ import annotations

import sys
from pathlib import Path

from chipcast.schema import Workload
from chipcast.workloads import render_v1

LLM_SUITE = "llm1"
FLUNG_REV = "black-forest-labs/flung-8b@38e2406e4850e04e78f2032a7ad4c07e57ce81fe"
FLUNG = {"d_model": 3584, "depth": 34, "swiglu_hidden": 9600, "vocab": 151936, "block": 128, "max_context": 16384, "time_freq": 256}  # fmt: skip
BF16 = 2
OPS_PER_LAYER = 57
OPS_OUTSIDE_LAYERS = 60
FLUNG_SETTINGS = {"default": (64, 4, 128 / 4.8), "fast32es": (32, 4, 128 / 6.5)}
PROMPT_CLASSES = {
    "code_write": (320, 70, 200, 420),
    "code_edit": (400, 380, 250, 520),
    "prose": (320, 60, 180, 420),
    "tool_call": (160, 560, 30, 140),
    "thinking": (512, 50, 350, 700),
    "long_ctx": (256, 17919, 100, 256),
}
LLM1_METRICS = ("tok_s", "ttft_ms")
METRICS = {"tok_s": "higher", "ttft_ms": "lower", "answer_ms": "lower", "pp_tok_s": "higher"}  # fmt: skip
MEASURE = {
    "tok_s": "median over the class prompts of e2e_tps (reply tokens / generate() wall s) in flung_bench.py",
    "ttft_ms": "median over the class prompts of 1000 * ttft_s (generate() start to first block) in flung_bench.py",
}


def flung_tally() -> dict[str, int]:
    d, h, v, depth = (FLUNG[k] for k in ("d_model", "swiglu_hidden", "vocab", "depth"))
    layer = 10 * d * d + 3 * h * d
    small = 5 * d * d + 2 * FLUNG["time_freq"] * d
    kv_pass = depth * 2 * d * BF16
    return {
        "weight_bytes": (depth * layer + small) * BF16,
        "head_bytes": v * d * BF16,
        "kv_bytes_per_token": 3 * kv_pass,
        "sampler_bytes": v * d * 8 + FLUNG["block"] * v * 61,
        "ops_per_forward": depth * OPS_PER_LAYER + OPS_OUTSIDE_LAYERS,
    }


def metric_of(w: Workload) -> dict[str, str]:
    if w.kind != "llm_decode":
        return {"name": "time_ms", "better": "lower"}
    name = str(w.params.get("metric"))
    if name not in METRICS:
        raise ValueError(
            f"{w.workload_id}: llm_decode metric must be one of {sorted(METRICS)}"
        )
    return {"name": name, "better": METRICS[name]}


def llm1_workloads() -> list[Workload]:
    tally = flung_tally()
    out = []
    for setting, (steps, stable, nfe) in FLUNG_SETTINGS.items():
        for cls, (budget, prompt, lo, hi) in PROMPT_CLASSES.items():
            for metric in LLM1_METRICS:
                params = {
                    "model": FLUNG_REV,
                    "quant": "bf16",
                    "decode_style": "flow_block",
                    "prompt_class": cls,
                    "max_new_tokens": budget,
                    "prompt_tokens": prompt,
                    "reply_tokens_lo": lo,
                    "reply_tokens_hi": hi,
                    "metric": metric,
                    "measure": MEASURE[metric],
                    "steps": steps,
                    "stable_stop": stable,
                    "nfe_per_block": round(nfe, 4),
                    "block_tokens": FLUNG["block"],
                    "max_context": FLUNG["max_context"],
                    **tally,
                    "family": f"llm_decode.flung8b.{setting}",
                }
                wid = f"llm1.flung8b.bf16.{setting}.{cls}.{metric}"
                out.append(
                    Workload.model_validate(
                        {"workload_id": wid, "suite": LLM_SUITE, "kind": "llm_decode",
                         "class": "transferable", "dtype": "bf16", "params": params}
                    )
                )  # fmt: skip
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("suites/llm1.yaml")
    target.write_text(render_v1(LLM_SUITE, llm1_workloads()), encoding="utf-8")
    print(f"wrote {target} ({len(llm1_workloads())} workloads)")
