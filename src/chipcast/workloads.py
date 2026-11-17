"""Suite v0 workloads and their analytic cost model (v2 section 4.4, S6).

`analytic(workload)` returns FLOPs and bytes moved from the shape alone. The predictors
use it instead of profiler counters (v2 S6: our workloads are known shapes).

Measurement units (decision, 17 Nov 2026): every measurement `value` is the median time
of one call in milliseconds (`metric.name == "time_ms"`), also for `copy` (GB/s is derived).

Qwen3-8B shapes come from its `config.json` (728 bytes, fetched 17 Nov 2026,
sha256 f7c4eadf...c30): hidden 4096, intermediate 12288, 32 query heads, 8 KV heads,
head_dim 128, vocab 151936.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from chipcast.schema import Workload

MIB = 1024 * 1024
GIB = 1024 * MIB

QWEN3_8B = {
    "hidden": 4096,
    "intermediate": 12288,
    "heads_q": 32,
    "heads_kv": 8,
    "head_dim": 128,
    "vocab": 151936,
}
# (N, K) of the unique projection shapes: q/o, k/v, gate/up, down. lm_head is added apart.
QWEN_LAYER_NK = [(4096, 4096), (1024, 4096), (12288, 4096), (4096, 12288)]
QWEN_LM_HEAD_NK = (QWEN3_8B["vocab"], QWEN3_8B["hidden"])

ELEM_BYTES = {"bf16": 2, "fp8": 1}
OUT_BYTES = 2  # GEMM output is bf16 for both dtypes


@dataclass(frozen=True)
class Analytic:
    flops: float
    bytes: float


def _gemm_mnk(w: Workload) -> tuple[int, int, int]:
    p = w.params
    return int(p["m"]), int(p["n"]), int(p["k"])


def analytic(w: Workload) -> Analytic:
    """FLOPs and bytes of one call. Raises ValueError for a shape the model does not know."""
    p = w.params
    if w.kind == "copy":
        n = int(p["bytes"])
        return Analytic(0.0, 2.0 * n)  # read + write
    if w.kind in ("gemm", "gemv"):
        m, n, k = _gemm_mnk(w)
        eb = ELEM_BYTES[w.dtype or "bf16"]
        return Analytic(
            2.0 * m * n * k, float((m * k + k * n) * eb + m * n * OUT_BYTES)
        )
    if w.kind == "attn_decode":
        b, length = int(p["batch"]), int(p["kv_len"])
        hq, hkv, d = int(p["heads_q"]), int(p["heads_kv"]), int(p["head_dim"])
        flops = 4.0 * b * hq * length * d  # QK^T and AV, one query token
        kv_bytes = 2.0 * b * hkv * length * d * 2  # K and V in bf16
        qo_bytes = 2.0 * b * hq * d * 2
        return Analytic(flops, kv_bytes + qo_bytes)
    if w.kind == "launch":
        return Analytic(0.0, 0.0)
    raise ValueError(f"no analytic model for kind {w.kind!r}")


def peak_field(w: Workload) -> str:
    """Card field (under `peak_tflops`) that bounds this workload's compute."""
    return "fp8" if w.dtype == "fp8" else "bf16"


def family(w: Workload) -> str:
    """Workload family for cluster resampling (kind x shape family)."""
    return str(w.params.get("family", w.kind))


def _w(wid: str, kind: str, dtype: str | None, **params: float | str) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": wid,
            "suite": "v0",
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def _gemm(dtype: str, m: int, n: int, k: int, fam: str) -> Workload:
    return _w(
        f"gemm_{dtype}.{m}x{n}x{k}",
        "gemm",
        dtype,
        m=m,
        n=n,
        k=k,
        family=f"gemm_{dtype}.{fam}",
    )


def v0_workloads() -> list[Workload]:
    out: list[Workload] = []
    for label, size in (("64MiB", 64 * MIB), ("256MiB", 256 * MIB), ("1GiB", GIB)):
        out.append(_w(f"copy.{label}", "copy", None, bytes=size, family="copy"))
    qwen_shapes = [*QWEN_LAYER_NK, QWEN_LM_HEAD_NK]
    for s in (1024, 2048, 4096, 8192):
        out.append(_gemm("bf16", s, s, s, "square"))
    for n, k in QWEN_LAYER_NK:
        for m in (1, 16, 128, 2048):
            out.append(_gemm("bf16", m, n, k, f"qwen3_8b.{n}x{k}"))
    for m in (16, 128, 2048):
        out.append(
            _gemm(
                "bf16",
                m,
                *QWEN_LM_HEAD_NK,
                f"qwen3_8b.{QWEN_LM_HEAD_NK[0]}x{QWEN_LM_HEAD_NK[1]}",
            )
        )
    for s in (2048, 4096, 8192):
        out.append(_gemm("fp8", s, s, s, "square"))
    for n, k in qwen_shapes:
        for m in (16, 128, 2048):
            out.append(_gemm("fp8", m, n, k, f"qwen3_8b.{n}x{k}"))
    for n, k in qwen_shapes:
        out.append(
            _w(
                f"decode_gemv.{n}x{k}",
                "gemv",
                "bf16",
                m=1,
                n=n,
                k=k,
                family=f"decode_gemv.{n}x{k}",
            )
        )
    q = QWEN3_8B
    for b in (1, 8):
        for kv in (1024, 8192, 32768):
            out.append(
                _w(
                    f"attn_decode.b{b}.kv{kv}",
                    "attn_decode",
                    "bf16",
                    batch=b,
                    kv_len=kv,
                    heads_q=q["heads_q"],
                    heads_kv=q["heads_kv"],
                    head_dim=q["head_dim"],
                    family=f"attn_decode.b{b}",
                )
            )
    out.append(_w("launch.empty", "launch", None, family="launch"))
    ids = [w.workload_id for w in out]
    assert len(ids) == len(set(ids)), "duplicate workload ids in suite v0"
    return out


def render_suite(workloads: list[Workload]) -> str:
    doc = {
        "suite": "v0",
        "note": "Generated by `python -m chipcast.workloads suites/v0.yaml`. Do not edit by hand.",
        "workloads": [w.dump() for w in workloads],
    }
    return yaml.safe_dump(doc, sort_keys=False, width=120)


def load_suite(path: Path) -> list[Workload]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Workload.model_validate(d) for d in raw["workloads"]]


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("suites/v0.yaml")
    target.write_text(render_suite(v0_workloads()), encoding="utf-8")
    print(f"wrote {target} ({len(v0_workloads())} workloads)")
