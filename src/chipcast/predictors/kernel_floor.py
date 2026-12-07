"""Candidate for issue #41: `spec_roofline` time plus a per-kernel floor, `t = roofline + n_kernels x floor`, with the floor taken from the measured 4090 launch rows (8.1 us eager, 0.8 us in graph replay)."""

from __future__ import annotations

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.spec_roofline import abstain, roofline_ms
from chipcast.schema import Workload

EAGER_FLOOR_US = 8.1
GRAPH_FLOOR_US = 0.8
TIMINGS = ("events", "graph")


def n_kernels(w: Workload) -> int:
    v = w.params.get("kernels", 1)
    if isinstance(v, bool) or not isinstance(v, int | float) or v != int(v) or v < 1:
        raise ValueError(
            f"{w.workload_id}: param 'kernels' must be a positive integer, got {v!r}"
        )
    return int(v)


def floor_us(w: Workload, timing: str) -> float:
    if timing not in TIMINGS:
        raise ValueError(f"timing must be one of {TIMINGS}, got {timing!r}")
    graph = timing == "graph" or w.params.get("mode") == "graph"
    return GRAPH_FLOOR_US if graph else EAGER_FLOOR_US


def kernel_floor_ms(w: Workload, card, timing: str = "events") -> float:
    return roofline_ms(w, card) + n_kernels(w) * floor_us(w, timing) * 1e-3


class KernelFloor:
    name = "kernel_floor"
    tier = "candidate"

    def __init__(self, timing: str = "events") -> None:
        if timing not in TIMINGS:
            raise ValueError(f"timing must be one of {TIMINGS}, got {timing!r}")
        self.timing = timing

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        try:
            point = kernel_floor_ms(ctx.workload, ctx.dst_card, self.timing)
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        note = f"floor {floor_us(ctx.workload, self.timing)} us x {n_kernels(ctx.workload)}"
        return Estimate(point, low, high, basis, notes=(note,)), None
