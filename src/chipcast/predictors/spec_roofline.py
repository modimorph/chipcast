"""P0 baseline: `t = max(FLOPs / peak_spec, bytes / bandwidth_spec)` from the target card only.

Every report must beat this predictor. It uses no measurement. It abstains when the card
lacks the number it needs, and for workloads with no FLOPs and no bytes (launch latency is
host-bound, so a roofline says nothing).
"""

from __future__ import annotations

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.schema import Card, Workload
from chipcast.workloads import analytic, bw_field, peak_field

BW_FIELDS = {
    "bw": ("mem_bandwidth_gb_s", "bandwidth"),
    "pcie": ("pcie_gb_s", "pcie_gb_s"),
    "nvme": ("nvme_read_gb_s", "nvme_read_gb_s (a host number; cards have none)"),
}


def card_number(card: Card, field: str) -> float:
    """A positive card number, or ValueError (a null field is a missing source)."""
    if field in BW_FIELDS:
        attr, label = BW_FIELDS[field]
        obj = getattr(card, attr, None)
    else:
        obj, label = getattr(card.peak_tflops, field), field
    v = obj.value if obj is not None else None
    if isinstance(v, bool) or not isinstance(v, int | float) or v <= 0:
        raise ValueError(f"{card.chip}: {label} is null")
    return float(v)


def roofline_ms(w: Workload, card: Card) -> float:
    """Roofline time in ms for one call on `card`."""
    a = analytic(w)
    if a.flops <= 0 and a.bytes <= 0:
        raise ValueError(
            f"{w.kind} has no FLOPs and no bytes; a roofline does not apply"
        )
    t_compute = (
        a.flops / (card_number(card, peak_field(w)) * 1e12) if a.flops > 0 else 0.0
    )
    t_memory = a.bytes / (card_number(card, bw_field(w)) * 1e9) if a.bytes > 0 else 0.0
    return max(t_compute, t_memory) * 1e3


def abstain(name: str, ctx: Context, why: str, check: str = "inputs") -> Abstention:
    return Abstention(
        workload_id=ctx.workload.workload_id,
        predictor=name,
        chip=ctx.dst_card.chip,
        failed_checks=[check],
        reasons=[why],
    )


class SpecRoofline:
    name = "spec_roofline"
    tier = "baseline"

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        try:
            point = roofline_ms(ctx.workload, ctx.dst_card)
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        return Estimate(point, low, high, basis), None
