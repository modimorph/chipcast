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

import random
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from chipcast.schema import Workload, copy_h2d_family, nvme_read_family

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


@dataclass(frozen=True)
class DType:
    """One supported dtype: bytes per input element, bytes per GEMM output element, card peak."""

    elem_bytes: int
    out_bytes: int
    peak: str  # field under `peak_tflops` on the card


# The only dtype table (issue #70). A dtype that is absent is refused with a clear error; it is
# never mapped to another dtype's peak.
# - fp16 is absent on purpose: the cards have no fp16 peak field, and the whitepaper rate
#   depends on the accumulate type (fp32 accumulate shares the bf16 rate; fp16 accumulate is 2x
#   on GeForce Ada). No sourced single number exists, so no number is invented.
# - int8 GEMM writes int32 (`torch._int_mm`), so its output is 4 bytes per element.
DTYPES = {
    "bf16": DType(2, 2, "bf16"),
    "fp8": DType(1, 2, "fp8"),  # GEMM output is bf16
    "int8": DType(1, 4, "int8"),
    "q8_0": DType(2, 2, "bf16"),
    "q4_k": DType(2, 2, "bf16"),
}
ELEM_BYTES = {k: v.elem_bytes for k, v in DTYPES.items()}


@dataclass(frozen=True)
class QuantWeights:
    block_bytes: int
    block_weights: int


QUANT = {
    "q8_0": QuantWeights(34, 32),
    "q4_k": QuantWeights(144, 256),
}


@dataclass(frozen=True)
class Analytic:
    flops: float
    bytes: float


def dtype_info(w: Workload) -> DType:
    """The table row of `w.dtype` (None means bf16). ValueError names the supported dtypes."""
    name = w.dtype or "bf16"
    if name not in DTYPES:
        raise ValueError(
            f"dtype {name!r} is not supported; supported dtypes: {', '.join(DTYPES)}"
        )
    return DTYPES[name]


def _check_attn_dtype(w: Workload) -> None:
    """attn_decode is modelled for a bf16 KV cache only: the bench measures nothing else."""
    if w.dtype not in (None, "bf16"):
        raise ValueError(
            f"attn_decode with dtype {w.dtype!r} is not supported: no bench for that KV "
            "dtype exists yet (issues #73, #83); only bf16 is modelled"
        )


def _dim(w: Workload, key: str) -> int:
    """A shape value that must be a positive whole number (no truncation, no zero or negative)."""
    v = w.params.get(key)
    if isinstance(v, bool) or not isinstance(v, int | float) or v != int(v) or v <= 0:
        raise ValueError(
            f"{w.workload_id}: param {key!r} must be a positive integer, got {v!r}"
        )
    return int(v)


def _gemm_mnk(w: Workload) -> tuple[int, int, int]:
    return _dim(w, "m"), _dim(w, "n"), _dim(w, "k")


def _quant_gemv(w: Workload) -> Analytic:
    if w.kind != "gemv":
        raise ValueError(
            f"dtype {w.dtype!r} is modelled for kind gemv only, not {w.kind!r} (issue #41)"
        )
    m, n, k = _gemm_mnk(w)
    q, dt = QUANT[w.dtype], DTYPES[w.dtype]
    if k % q.block_weights:
        raise ValueError(
            f"{w.workload_id}: k={k} is not a multiple of the {w.dtype} block ({q.block_weights})"
        )
    weight = n * (k // q.block_weights) * q.block_bytes
    return Analytic(
        2.0 * m * n * k, float(m * k * dt.elem_bytes + weight + m * n * dt.out_bytes)
    )


def analytic(w: Workload) -> Analytic:
    """FLOPs and bytes of one call. Raises ValueError for a shape the model does not know."""
    if w.kind == "copy":
        n = _dim(w, "bytes")
        return Analytic(0.0, 2.0 * n)  # read + write
    if w.kind in ("copy_h2d", "nvme_read"):
        return Analytic(0.0, float(_dim(w, "bytes")))
    if w.kind == "moe_offload_decode":
        raise ValueError(
            "moe_offload_decode is a per-token tier split, not one call; see offload_bytes"
        )
    if w.kind in ("gemm", "gemv") and w.dtype in QUANT:
        return _quant_gemv(w)
    if w.kind in ("gemm", "gemv"):
        m, n, k = _gemm_mnk(w)
        dt = dtype_info(w)
        return Analytic(
            2.0 * m * n * k,
            float((m * k + k * n) * dt.elem_bytes + m * n * dt.out_bytes),
        )
    if w.kind == "attn_prefill":
        b, d = _dim(w, "batch"), _dim(w, "head_dim")
        hq, hkv = _dim(w, "heads_q"), _dim(w, "heads_kv")
        sq, skv = _dim(w, "seq_q"), _dim(w, "seq_kv")
        pairs = sq * skv
        if w.params["causal"]:
            pairs -= sq * (sq - 1) // 2
        elements = 2 * b * d * (hq * sq + hkv * skv)
        return Analytic(4 * b * hq * d * pairs, elements * dtype_info(w).elem_bytes)
    if w.kind == "attn_decode":
        _check_attn_dtype(w)
        b, length = _dim(w, "batch"), _dim(w, "kv_len")
        hq, hkv, d = _dim(w, "heads_q"), _dim(w, "heads_kv"), _dim(w, "head_dim")
        flops = 4.0 * b * hq * length * d  # QK^T and AV, one query token
        kv_bytes = 2.0 * b * hkv * length * d * 2  # K and V in bf16
        qo_bytes = 2.0 * b * hq * d * 2
        return Analytic(flops, kv_bytes + qo_bytes)
    if w.kind == "launch":
        return Analytic(0.0, 0.0)
    raise ValueError(f"no analytic model for kind {w.kind!r}")


def peak_field(w: Workload) -> str:
    """Card field (under `peak_tflops`) that bounds this workload's compute."""
    if w.kind == "attn_decode":
        _check_attn_dtype(w)
        return "bf16"
    return dtype_info(w).peak


def bw_field(w: Workload) -> str:
    return {"copy_h2d": "pcie", "nvme_read": "nvme"}.get(w.kind, "bw")


@dataclass(frozen=True)
class OffloadBytes:
    vram: float
    ram_cpu: float
    link: float


def offload_bytes(w: Workload) -> OffloadBytes:
    if w.kind != "moe_offload_decode":
        raise ValueError(f"no offload tier split for kind {w.kind!r}")
    p = w.params
    experts, dense = float(p["expert_bytes"]), float(p["dense_bytes"])
    resident, cpu = float(p["resident_share"]), float(p["cpu_share"])
    host = (1.0 - resident) * experts
    return OffloadBytes(dense + resident * experts, host * cpu, host * (1.0 - cpu))


def family(w: Workload) -> str:
    """Workload family for cluster resampling (kind x shape family)."""
    if w.kind == "copy_h2d":
        return copy_h2d_family(w.params["pinned"])
    if w.kind == "nvme_read":
        return nvme_read_family(w.params["direct"])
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


# ------------------------------------------------------------------ suite v1 (issue #48, part 1)
# Shapes no chip has measured. v1c: calibration. v1x: dev rows (4090 first). v1y: test rows
# (H100 only). v1x and v1y share no (N, K) pair. All ids start with `v1.`, so none meets a v0 id.
V1_SEED = 20261122  # splits pairs and copy sizes between v1x and v1y
V1_SHUFFLE_SEED = 20261123  # run order inside each file
# (N, K, model tag). Config values read from each model's config.json on 22 Nov 2026. Left out on
# purpose: (4096, 4096) and (1024, 4096) (Qwen3-8B pairs in v0) and (8192, 8192) (a v0 square).
V1_PAIRS = [
    (14336, 4096, "llama31_8b"),
    (4096, 14336, "llama31_8b"),
    (128256, 4096, "llama31_8b"),
    (32768, 4096, "mistral7b_v03"),
    (5120, 5120, "qwen3_14b"),
    (1024, 5120, "qwen3_14b"),
    (17408, 5120, "qwen3_14b"),
    (5120, 17408, "qwen3_14b"),
    (151936, 5120, "qwen3_14b"),
    (8192, 5120, "qwen3_32b"),
    (5120, 8192, "qwen3_32b"),
    (25600, 5120, "qwen3_32b"),
    (5120, 25600, "qwen3_32b"),
    (1024, 8192, "llama33_70b"),
    (28672, 8192, "llama33_70b"),
    (8192, 28672, "llama33_70b"),
    (128256, 8192, "llama33_70b"),
]
V1_BF16_M = {
    "small_m": [1, 2, 4, 8, 12],  # m = 1 is kind gemv, as in v0
    "mid_m": [32, 64, 256, 512, 1024],
    "large_m": [2048, 3072, 4096, 6144, 8192],
}
V1_FP8_M = [16, 64, 256, 1024, 4096]
V1_UNALIGNED_M = [8, 256, 2048]  # N' = N - 40: a multiple of 8, not of 64
V1_UNALIGNED_PAIRS = 5  # the largest pairs of each block
V1_COPY_MIB = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 96, 128, 192, 384, 512, 768]
V1_ATTN = [(40, 8, 128, "qwen3_14b"), (64, 8, 128, "qwen3_32b"), (32, 32, 128, "mha32")]
V1_ATTN_BATCH = [2, 4, 16]
V1_ATTN_KV = [512, 2048, 4096, 16384]
V1_ATTN_KV_CAP = 4 * GIB  # K plus V bytes per call
V1_CAL_GEMM = [("bf16", 12288), ("bf16", 16384), ("fp8", 12288), ("fp8", 16384)]
V1_CAL_COPY_MIB = [1536, 2048, 3072]
V1_SUITES = ("v1c", "v1x", "v1y")


def _split_by_coin(items: list, key) -> tuple[list, list]:
    """Sort by `key`, take couples; a seeded coin sends one of each couple to Y. Odd one: Y."""
    rng = random.Random(V1_SEED)
    s = sorted(items, key=key)
    x: list = []
    y: list = []
    for i in range(0, len(s) - 1, 2):
        a, b = s[i], s[i + 1]
        if rng.random() < 0.5:
            x.append(a)
            y.append(b)
        else:
            y.append(a)
            x.append(b)
    if len(s) % 2:
        y.append(s[-1])
    return x, y


def _v1(suite: str, wid: str, kind: str, dtype: str | None, **params) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": f"v1.{wid}",
            "suite": suite,
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def _v1_gemm(suite, dtype, m, n, k, fam) -> Workload:
    if m == 1:
        return _v1(suite, f"decode_gemv.{n}x{k}", "gemv", dtype, m=m, n=n, k=k,
                   family=f"decode_gemv.{n}x{k}")  # fmt: skip
    return _v1(suite, f"gemm_{dtype}.{m}x{n}x{k}", "gemm", dtype, m=m, n=n, k=k,
               family=f"gemm_{dtype}.{fam}")  # fmt: skip


def v1_suites() -> tuple[dict[str, list[Workload]], dict[str, str]]:
    """The three suite v1 blocks (shuffled run order) and the regime of every id."""
    xp, yp = _split_by_coin(V1_PAIRS, key=lambda p: (p[0] * p[1], p[0]))
    out: dict[str, list[Workload]] = {s: [] for s in V1_SUITES}
    regime: dict[str, str] = {}

    def add(w: Workload, reg: str) -> None:
        out[w.suite].append(w)
        regime[w.workload_id] = reg

    for suite, pairs in (("v1x", xp), ("v1y", yp)):
        for n, k, tag in pairs:
            for reg, ms in V1_BF16_M.items():
                for m in ms:
                    add(_v1_gemm(suite, "bf16", m, n, k, f"{tag}.{n}x{k}"), reg)
            for m in V1_FP8_M:
                add(_v1_gemm(suite, "fp8", m, n, k, f"{tag}.{n}x{k}"), "fp8")
        big = sorted(pairs, key=lambda p: (-p[0] * p[1], p[0]))[:V1_UNALIGNED_PAIRS]
        for n, k, tag in big:
            for m in V1_UNALIGNED_M:
                fam = f"{tag}.{n - 40}x{k}.unaligned"
                add(_v1_gemm(suite, "bf16", m, n - 40, k, fam), "unaligned_n")
    cx, cy = _split_by_coin(V1_COPY_MIB, key=lambda v: v)
    for suite, sizes in (("v1x", cx), ("v1y", cy)):
        for s in sizes:
            add(_v1(suite, f"copy.{s}MiB", "copy", None, bytes=s * MIB, family="copy"),
                "memory_bound")  # fmt: skip
    for hq, hkv, d, tag in V1_ATTN:  # 4090 only: v1x has them, v1y has none
        for b in V1_ATTN_BATCH:
            for kv in V1_ATTN_KV:
                assert 2 * b * hkv * kv * d * 2 <= V1_ATTN_KV_CAP
                add(_v1("v1x", f"attn_decode.hq{hq}kv{hkv}.b{b}.kv{kv}", "attn_decode",
                        "bf16", batch=b, kv_len=kv, heads_q=hq, heads_kv=hkv, head_dim=d,
                        family=f"attn_decode.hq{hq}kv{hkv}.b{b}"), "attn_decode_4090_only")  # fmt: skip
    for dt, s in V1_CAL_GEMM:
        add(_v1("v1c", f"gemm_{dt}.{s}x{s}x{s}", "gemm", dt, m=s, n=s, k=s,
                family=f"gemm_{dt}.square"), "calibration")  # fmt: skip
    for s in V1_CAL_COPY_MIB:
        add(_v1("v1c", f"copy.{s}MiB", "copy", None, bytes=s * MIB, family="copy"),
            "calibration")  # fmt: skip
    for suite in V1_SUITES:
        random.Random(V1_SHUFFLE_SEED).shuffle(out[suite])
    return out, regime


def render_v1(suite: str, workloads: list[Workload]) -> str:
    """Compact text: one flow-style line per workload (about 215 lines for v1x)."""
    head = f"suite: {suite}\nnote: Generated by `chipcast.workloads.render_v1`. Do not edit by hand.\n"
    rows = (
        "- "
        + yaml.safe_dump(
            w.dump(), sort_keys=False, default_flow_style=True, width=10**6
        ).strip()
        for w in workloads
    )
    return head + "workloads:\n" + "\n".join(rows) + "\n"


def g1_workloads() -> list[Workload]:
    w = _w("launch.graph", "launch", None, family="launch.graph", mode="graph")
    return [w.model_copy(update={"suite": "g1"})]


C4_GEMV_NK = [
    (512, 512),
    (1024, 1024),
    (1024, 4096),
    (2048, 4096),
    (4096, 4096),
    (8192, 4096),
    (12288, 4096),
    (4096, 12288),
    (32768, 4096),
    (151936, 4096),
]
C4_GEMV_DTYPES = ("bf16", "fp8", "q8_0", "q4_k")
C4_COPY_BYTES = [256 * 1024, 2 * MIB, 8 * MIB, 16 * MIB, 64 * MIB, 256 * MIB]
C4_ATTN = [(1, 512), (1, 2048), (1, 8192), (4, 2048), (4, 8192)]


def _c4(wid: str, kind: str, dtype: str | None, **params) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": f"c4.{wid}",
            "suite": "c4q",
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def c4q_workloads() -> list[Workload]:
    out: list[Workload] = []
    for dt in C4_GEMV_DTYPES:
        for n, k in C4_GEMV_NK:
            out.append(
                _c4(f"gemv_{dt}.{n}x{k}", "gemv", dt, m=1, n=n, k=k, kernels=1,
                    family=f"c4.gemv_{dt}")
            )  # fmt: skip
    for b in C4_COPY_BYTES:
        label = f"{b // MIB}MiB" if b >= MIB else f"{b // 1024}KiB"
        out.append(
            _c4(f"copy.{label}", "copy", None, bytes=b, kernels=1, family="c4.copy")
        )
    q = QWEN3_8B
    for b, kv in C4_ATTN:
        out.append(
            _c4(f"attn_decode.b{b}.kv{kv}", "attn_decode", "bf16", batch=b, kv_len=kv,
                heads_q=q["heads_q"], heads_kv=q["heads_kv"], head_dim=q["head_dim"],
                kernels=2, family="c4.attn_decode")
        )  # fmt: skip
    ids = [w.workload_id for w in out]
    assert len(ids) == len(set(ids)), "duplicate workload ids in suite c4q"
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("suites/v0.yaml")
    target.write_text(render_suite(v0_workloads()), encoding="utf-8")
    print(f"wrote {target} ({len(v0_workloads())} workloads)")
