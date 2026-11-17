"""Synthetic cards and observations with round numbers, so predictor tests are hand-computable."""

from __future__ import annotations

from typing import Any

from chipcast.predictors.base import Observation
from chipcast.schema import Card, Kernel, Workload
from chipcast.workloads import GIB, _gemm, _w


def _f(value: Any) -> dict[str, Any]:
    if value is None:
        return {"value": None, "provenance": "spec"}
    return {
        "value": value,
        "provenance": "spec",
        "source": "https://example.invalid/spec",
        "date": "2026-11-17",
    }


def make_card(
    chip: str,
    arch: str,
    bw: float | None,
    bf16: float | None,
    fp8: float | None = None,
    sms: int | None = 100,
) -> Card:
    return Card.model_validate(
        {
            "schema": "chipcast.card/v1",
            "chip": chip,
            "name": chip,
            "arch": arch,
            "mem_bandwidth_gb_s": _f(bw),
            "peak_tflops": {
                "bf16": _f(bf16),
                "fp8": _f(fp8),
                "fp4": _f(None),
                "int8": _f(None),
            },
            "sm_count": _f(sms),
            "l2_mib": _f(None),
            "boost_clock_mhz": _f(None),
            "features": {
                k: {
                    "value": False,
                    "provenance": "spec",
                    "source": "https://example.invalid/s",
                    "date": "2026-11-17",
                }
                for k in ("tma", "wgmma", "tcgen05", "fp4", "nvlink")
            },
        }
    )


# Source: 1000 GB/s, 100 TFLOPS bf16 (ridge 100 FLOP/B). Target: 4x the bandwidth, 4x compute.
SRC = make_card("srcchip", "sm_89", bw=1000, bf16=100, fp8=200, sms=100)
DST = make_card("dstchip", "sm_90", bw=4000, bf16=400, fp8=800, sms=200)
# Same instruction class as SRC (both sm_90): lets a GEMM reach the slice.
SRC90 = make_card("src90", "sm_90", bw=1000, bf16=100, fp8=200, sms=100)
DST90 = make_card("dst90", "sm_90", bw=4000, bf16=400, fp8=800, sms=100)


def kern(blocks: int, threads: int = 256, cls: str = "none", name: str = "k") -> Kernel:
    return Kernel(
        name=name, grid=[blocks, 1, 1], block=[threads, 1, 1], instr_class=cls
    )  # type: ignore[arg-type]


def obs(w: Workload, ms: float, *kernels: Kernel, chip: str = "srcchip") -> Observation:
    return Observation(w.workload_id, chip, ms, tuple(kernels))


def copy_1gib() -> Workload:
    return _w("copy.1GiB", "copy", None, bytes=GIB, family="copy")


def gemm(dtype: str, m: int, n: int, k: int) -> Workload:
    return _gemm(dtype, m, n, k, "test")
