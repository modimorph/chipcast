"""Shared bench helpers. Standalone on purpose: no `chipcast` import, no torch at import time.

The bench runs on the 4090 (WSL, plan40 torch) and inside Modal. Only `pyyaml` is needed
besides torch. `torch` is imported inside the functions that need a GPU, so
`run_suite.py --dry-run` works on the Mac without torch.

Timing rule (v2 S4.4, v3 S7): 10 warm-up and 50 timed iterations in ONE process run, per-call
CUDA events, median and IQR. The profiler pass comes AFTER the timed loop and is never timed.
"""

from __future__ import annotations

import importlib.metadata
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

MIB = 1024 * 1024
POOL_BYTES = (
    512 * MIB
)  # rotate inputs over at least this much memory so weights miss L2
MAX_POOL = 32


class Skip(Exception):
    """The workload cannot run on this build or chip. The record is skipped, never faked."""


@dataclass
class Bench:
    fn: Callable[[], Any]
    divisor: int = 1  # calls of the measured op inside one `fn()` (launch latency)
    pool: int = 1


# ------------------------------------------------------------------ suite and analytic model


def load_suite(path: Path) -> list[dict[str, Any]]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return list(raw["workloads"])


# Held-out keys of suite v1y (#48) for a bench with no package; a test pins them to the generator.
NK = {(14336, 4096), (1024, 5120), (5120, 5120), (8192, 5120), (25600, 5120)}
NK |= {(151936, 5120), (5120, 25600), (8192, 28672), (128256, 8192)}
NK_UNALIGNED = {
    (25560, 5120),
    (151896, 5120),
    (5080, 25600),
    (8152, 28672),
    (128216, 8192),
}
M = (1, 2, 4, 8, 12, 16, 32, 64, 256, 512, 1024, 2048, 3072, 4096, 6144, 8192)
HELD_KEYS = {("mm", n, k) for n, k in NK | NK_UNALIGNED}
HELD_KEYS |= {("t", n, m, k) for n, k in NK for m in M}
HELD_KEYS |= {("t", n, m, k) for n, k in NK_UNALIGNED for m in (8, 256, 2048)}
HELD_KEYS |= {("copy", s * MIB) for s in (1, 3, 6, 12, 32, 48, 128, 512, 768)}
FREEZE_FIRST_KINDS = frozenset({"copy_h2d"})


def keys(w: dict[str, Any]) -> set[tuple]:
    p, kind = w.get("params") or {}, w.get("kind")
    if kind in ("gemm", "gemv"):
        m, n, k = (int(p[x]) for x in "mnk")
        return {("mm", n, k), ("t", m, n, k)}
    return {("copy", int(p["bytes"]))} if kind == "copy" else set()


def held_out(w: dict[str, Any]) -> bool:
    """A row with a held-out key, under any id. Unreadable params: held out."""
    try:
        return bool(keys(w) & HELD_KEYS)
    except (KeyError, TypeError, ValueError, AttributeError):
        return True


def needs_freeze(w: dict[str, Any]) -> bool:
    return held_out(w) or w.get("kind") in FREEZE_FIRST_KINDS


QUANT_BLOCKS = {"q8_0": (34, 32), "q4_k": (144, 256)}


def analytic(w: dict[str, Any]) -> tuple[float, float]:
    """(flops, bytes) of one call. Mirrors `chipcast.workloads.analytic` (a test checks it)."""
    p, kind = w["params"], w["kind"]
    if kind == "copy":
        return 0.0, 2.0 * int(p["bytes"])
    if kind == "copy_h2d":
        return 0.0, float(int(p["bytes"]))
    if kind == "gemv" and w["dtype"] in QUANT_BLOCKS:
        m, n, k = int(p["m"]), int(p["n"]), int(p["k"])
        block_bytes, block_weights = QUANT_BLOCKS[w["dtype"]]
        weight = n * (k // block_weights) * block_bytes
        return 2.0 * m * n * k, float(m * k * 2 + weight + m * n * 2)
    if kind in ("gemm", "gemv"):
        m, n, k = int(p["m"]), int(p["n"]), int(p["k"])
        eb = {"bf16": 2, "fp8": 1}[w["dtype"] or "bf16"]
        return 2.0 * m * n * k, float((m * k + k * n) * eb + m * n * 2)
    if kind == "attn_decode":
        b, length = int(p["batch"]), int(p["kv_len"])
        hq, hkv, d = int(p["heads_q"]), int(p["heads_kv"]), int(p["head_dim"])
        return (
            4.0 * b * hq * length * d,
            2.0 * b * hkv * length * d * 2 + 2.0 * b * hq * d * 2,
        )
    if kind == "launch":
        return 0.0, 0.0
    raise ValueError(f"unknown kind {kind!r}")


def pool_size(bytes_per_copy: int) -> int:
    return max(1, min(MAX_POOL, math.ceil(POOL_BYTES / max(1, bytes_per_copy))))


# ------------------------------------------------------------------ statistics


def quantile(sorted_vals: list[float], q: float) -> float:
    pos = q * (len(sorted_vals) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def summarize(ms: list[float]) -> tuple[float, float, float]:
    """(median, q25, q75) of per-call times in ms."""
    s = sorted(ms)
    return quantile(s, 0.5), quantile(s, 0.25), quantile(s, 0.75)


def time_cuda(b: Bench, warmup: int, iters: int) -> tuple[float, float, float]:
    """Per-call CUDA-event timing. Returns (median_ms, q25_ms, q75_ms) per measured op."""
    import torch

    for _ in range(warmup):
        b.fn()
    torch.cuda.synchronize()
    starts = [torch.cuda.Event(enable_timing=True) for _ in range(iters)]
    ends = [torch.cuda.Event(enable_timing=True) for _ in range(iters)]
    for i in range(iters):
        starts[i].record()
        b.fn()
        ends[i].record()
    torch.cuda.synchronize()
    return summarize([s.elapsed_time(e) / b.divisor for s, e in zip(starts, ends)])


GRAPH_TIMING = "cuda_graph/v1"
GRAPH_TARGET_MS = 1.0
GRAPH_MAX_CALLS = 4096
GRAPH_PROBE = 5
HYBRID_MAX_MS = 0.18


def graph_calls(
    call_ms: float, pool: int = 1, target_ms: float = GRAPH_TARGET_MS
) -> int:
    need = math.ceil(target_ms / call_ms) if call_ms > 0 else GRAPH_MAX_CALLS
    return max(1, min(GRAPH_MAX_CALLS, max(need, pool)))


def _event_ms(fn: Callable[[], Any], n: int) -> list[float]:
    import torch

    starts = [torch.cuda.Event(enable_timing=True) for _ in range(n)]
    ends = [torch.cuda.Event(enable_timing=True) for _ in range(n)]
    for i in range(n):
        starts[i].record()
        fn()
        ends[i].record()
    torch.cuda.synchronize()
    return [s.elapsed_time(e) for s, e in zip(starts, ends)]


def capture(b: Bench, k: int, *, keep: bool = False) -> tuple[Any, list[Any]]:
    import torch

    side = torch.cuda.Stream()
    side.wait_stream(torch.cuda.current_stream())
    with torch.cuda.stream(side):
        for _ in range(3):
            b.fn()
    torch.cuda.current_stream().wait_stream(side)
    g = torch.cuda.CUDAGraph()
    try:
        with torch.cuda.graph(g):
            outs = [b.fn().clone() if keep else b.fn() for _ in range(k)]
    except RuntimeError as e:
        raise Skip(f"CUDA graph capture failed: {str(e)[:160]}") from e
    return g, outs


def time_graph(
    b: Bench, warmup: int, iters: int, target_ms: float = GRAPH_TARGET_MS
) -> tuple[float, float, float, int]:
    import torch

    for _ in range(warmup):
        b.fn()
    torch.cuda.synchronize()
    k = graph_calls(summarize(_event_ms(b.fn, GRAPH_PROBE))[0], b.pool, target_ms)
    g, _ = capture(b, k)
    g.replay()
    torch.cuda.synchronize()
    replay_ms = summarize(_event_ms(g.replay, GRAPH_PROBE))[0]
    if replay_ms < target_ms and k < GRAPH_MAX_CALLS:
        k = graph_calls(replay_ms / k, b.pool, target_ms)
        del g
        g, _ = capture(b, k)
    for _ in range(warmup):
        g.replay()
    torch.cuda.synchronize()
    per = k * b.divisor
    med, q25, q75 = summarize([t / per for t in _event_ms(g.replay, iters)])
    return med, q25, q75, k


# ------------------------------------------------------------------ kernel capture (untimed)

# Ordered (first match wins). Tensor-core patterns come before the `none` patterns.
# Seen in a real trace on the 4090 (17 Nov 2026, torch 2.14.1+cu130): `ampere_bf16_s16816gemm_*`
# (mma_sync), `gemvx::kernel` (none), `pytorch_flash::flash_fwd_splitkv_kernel` (mma_sync),
# `flash_fwd_splitkv_combine_kernel` (none). UNVERIFIED: the sm90 / sm100 patterns
# (`sm90_xmma_gemm_*`, `nvjet_sm90_*`, `nvjet_sm100_*`, cuBLAS naming as the author knows it);
# they are checked on the first Hopper/Blackwell run (S15). A name that matches nothing is
# `unknown`, which keeps the workload out of the slice (fail closed).
CLASS_PATTERNS: list[tuple[str, str]] = [
    (
        "none",
        r"splitkv_combine|gemvx",
    ),  # helpers whose names also contain tensor-core words
    ("tcgen05", r"tcgen05|nvjet_sm10\d|sm10\d_xmma_gemm|sm10\d.*gemm"),
    ("wgmma", r"wgmma|nvjet_sm90|sm90_xmma_gemm|sm90.*gemm|hopper.*gemm"),
    (
        "mma_sync",
        (
            r"s16816|s1688|sm8\d_xmma_gemm|nvjet_sm8\d|cutlass_80_tensorop|ampere_.*gemm"
            r"|tensorop|mma_sync|flash_fwd|fmha|sm8\d.*gemm"
        ),
    ),
    (
        "none",
        (
            r"elementwise|memset|memcpy|copy_kernel|fill_kernel|vectorized|unrolled|"
            r"reduce_kernel|distribution_|index_|launch_cleanup|empty"
        ),
    ),
]


def classify_kernel(name: str) -> str:
    low = name.lower()
    for cls, pat in CLASS_PATTERNS:
        if re.search(pat, low):
            return cls
    return "unknown"


def kernels_from_trace(trace: dict[str, Any], limit: int = 32) -> list[dict[str, Any]]:
    """Kernel launches (name, grid, block, instr_class) from a Chrome trace of torch.profiler."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[int, ...], tuple[int, ...]]] = set()
    for ev in trace.get("traceEvents", []):
        if ev.get("cat") != "kernel":
            continue
        args = ev.get("args") or {}
        grid, block = args.get("grid"), args.get("block")
        if not (
            isinstance(grid, list)
            and isinstance(block, list)
            and len(grid) == 3
            and len(block) == 3
        ):
            grid, block = (
                [0, 0, 0],
                [0, 0, 0],
            )  # unknown: preconditions fail closed on it
        name = str(ev.get("name", ""))
        key = (name, tuple(grid), tuple(block))
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "name": name,
                "grid": [int(x) for x in grid],
                "block": [int(x) for x in block],
                "instr_class": classify_kernel(name),
            }
        )
        if len(out) >= limit:
            break
    return out


def profile_kernels(b: Bench) -> list[dict[str, Any]]:
    """One UNTIMED iteration under torch.profiler. Never part of the timed numbers."""
    import torch
    from torch.profiler import ProfilerActivity, profile

    torch.cuda.synchronize()
    with profile(activities=[ProfilerActivity.CPU, ProfilerActivity.CUDA]) as prof:
        b.fn()
        torch.cuda.synchronize()
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "trace.json"
        prof.export_chrome_trace(str(path))
        trace = json.loads(path.read_text(encoding="utf-8"))
    return kernels_from_trace(trace)


# ------------------------------------------------------------------ environment capture

SMI_FIELDS = "name,driver_version,clocks.sm,clocks.mem,power.limit,temperature.gpu"
SMI_THROTTLE_NAMES = ("clocks_event_reasons.active", "clocks_throttle_reasons.active")


def _smi(fields: str) -> list[str]:
    p = subprocess.run(
        ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return [x.strip() for x in p.stdout.strip().splitlines()[0].split(",")]


def _num(text: str, what: str) -> float:
    try:
        return float(text)
    except ValueError as e:
        raise RuntimeError(
            f"nvidia-smi gave {text!r} for {what}; refusing to invent a value"
        ) from e


def parse_smi(row: list[str], throttle: str) -> dict[str, Any]:
    name, driver, sm, mem, power, temp = row
    return {
        "gpu_name": name,
        "driver": driver,
        "sm_clock_mhz": int(_num(sm, "clocks.sm")),
        "mem_clock_mhz": int(_num(mem, "clocks.mem")),
        "power_limit_w": _num(power, "power.limit"),
        "temp_c": _num(temp, "temperature.gpu"),
        "throttle_reasons": throttle,
    }


def capture_env() -> dict[str, Any]:
    """The `env` object of a measurement (schema `EnvInfo`). Needs torch and nvidia-smi."""
    import torch

    row = _smi(SMI_FIELDS)
    throttle = ""
    for field in SMI_THROTTLE_NAMES:
        try:
            throttle = _smi(field)[0]
            break
        except (subprocess.CalledProcessError, IndexError):
            continue
    env = parse_smi(row, throttle)
    cublas = "unknown"
    for pkg in ("nvidia-cublas", "nvidia-cublas-cu12", "nvidia-cublas-cu13"):
        try:
            cublas = importlib.metadata.version(pkg)
            break
        except importlib.metadata.PackageNotFoundError:
            continue
    env.update(
        cuda=str(torch.version.cuda),
        torch=str(torch.__version__),
        cublas=cublas,
        clocks_locked=False,  # the bench never locks clocks
        ncu_available=shutil.which("ncu") is not None,
    )
    return env


# ------------------------------------------------------------------ SM clock under load (issue #7)

# The clock read at suite start (`capture_env`) sees an idle GPU. A GEMM runs at the loaded clock,
# which can be above the boost clock a datasheet peak assumes (4090: 2595 MHz measured against the
# 2520 MHz of the 330.3 TFLOPS fp8 peak). So the bench reads `clocks.sm` and the throttle reasons
# again while the GPU is busy with a workload and stores them in that workload's `env` block.
LOAD_TARGET_S = 1.0  # queue about this much GPU work, then read the clock
LOAD_MAX_CALLS = 2000
LOAD_MIN_BUSY_S = (
    0.5  # a workload too short to keep the GPU busy this long gets no sample
)


def sample_loaded_clock(
    b: Bench, median_ms: float, *, target_s: float = LOAD_TARGET_S
) -> dict[str, Any]:
    """Queue `target_s` of this workload on the GPU, read `clocks.sm` and the throttle reasons
    while the queue runs, then wait for it. Untimed: it runs after the timed loop and never
    enters a timed number.

    Returns `loaded_sm_clock_mhz`, `loaded_throttle_reasons` and `loaded_busy_ms` (the GPU work
    queued, an upper bound on how long the GPU stayed busy). Returns {} when the workload is too
    short to hold the GPU busy for `LOAD_MIN_BUSY_S` even at `LOAD_MAX_CALLS` calls, or when the
    clock cannot be read. A missing sample is a missing sample: nothing is invented.
    """
    call_ms = median_ms * getattr(b, "divisor", 1)
    if call_ms * LOAD_MAX_CALLS < LOAD_MIN_BUSY_S * 1000.0:
        return {}
    n = max(1, min(LOAD_MAX_CALLS, math.ceil(target_s * 1000.0 / call_ms)))
    try:
        import torch

        for _ in range(n):
            b.fn()  # asynchronous: the launches return before the kernels finish
        sm = int(_num(_smi("clocks.sm")[0], "clocks.sm"))
        throttle = ""
        for field in SMI_THROTTLE_NAMES:
            try:
                throttle = _smi(field)[0]
                break
            except (subprocess.CalledProcessError, IndexError):
                continue
        torch.cuda.synchronize()
    except Exception as e:  # noqa: BLE001 - a failed sample must not stop the suite
        print(f"LOADCLOCK unavailable: {type(e).__name__}: {e}", file=sys.stderr)
        return {}
    return {
        "loaded_sm_clock_mhz": sm,
        "loaded_throttle_reasons": throttle,
        "loaded_busy_ms": round(n * call_ms, 3),
    }


PCIE_FIELDS = "pcie.link.gen.current,pcie.link.width.current,pcie.link.gen.max,pcie.link.width.max"
PCIE_KEYS = ("loaded_pcie_link_gen", "loaded_pcie_link_width", "pcie_link_gen_max", "pcie_link_width_max")  # fmt: skip


def sample_loaded_pcie(b: Bench, *, lead_s: float = 0.2, max_s: float = 10.0) -> dict[str, Any]:  # fmt: skip
    import threading
    import time

    got: dict[str, Any] = {}

    def read() -> None:
        time.sleep(lead_s)
        try:
            got["row"] = _smi(PCIE_FIELDS)
        except Exception as e:  # noqa: BLE001
            got["error"] = e

    try:
        import torch

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        stop = time.monotonic() + max_s
        while reader.is_alive() and time.monotonic() < stop:
            b.fn()
            torch.cuda.synchronize()
        row = got.get("row") or []
        if len(row) != len(PCIE_KEYS):
            raise RuntimeError(got.get("error") or (f"nvidia-smi gave {row!r}" if row else f"no PCIe read within {max_s} s"))  # fmt: skip
        out = {k: int(_num(v, k)) for k, v in zip(PCIE_KEYS, row)}
    except Exception as e:  # noqa: BLE001
        print(f"PCIE unavailable: {type(e).__name__}: {e}", file=sys.stderr)
        return {}
    if list(out.values())[:2] != list(out.values())[2:]:
        print(f"PCIE below max under load: {json.dumps(out)}", file=sys.stderr)
    return out


def extra_env_info() -> dict[str, Any]:
    """Arch list and backend flags (v2 S7). Not part of a measurement; printed to stderr."""
    import torch

    return {
        "arch_list": list(torch.cuda.get_arch_list()),
        "capability": list(torch.cuda.get_device_capability(0)),
        "tf32_matmul": bool(torch.backends.cuda.matmul.allow_tf32),
        "bf16_reduced_precision": bool(
            torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction
        ),
        "flash_sdp": bool(torch.backends.cuda.flash_sdp_enabled()),
        "mem_efficient_sdp": bool(torch.backends.cuda.mem_efficient_sdp_enabled()),
        "math_sdp": bool(torch.backends.cuda.math_sdp_enabled()),
        "cudnn_sdp": bool(
            getattr(torch.backends.cuda, "cudnn_sdp_enabled", lambda: False)()
        ),
    }
