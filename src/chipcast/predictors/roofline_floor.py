"""P2 candidate, sum form (issue #46, D46-3): `t = t_launch + max(FLOPs / P_ach, bytes / BW_ach)`.

All three constants come from the TARGET card and nothing else:
- `P_ach`: the card's `measured` dense peak for the workload's dtype (best square GEMM),
- `BW_ach`: the card's `measured` memory bandwidth (best copy),
- `t_launch`: the card's `launch_empty_us` (a `launch.empty` median, microseconds).
No fitting, no source run, no suite or shape input. A missing key abstains with the key's name, so
the predictor does nothing on a card that was never measured. The `max` form lost the look-back
(LOFO MdAPE 19.4% against 4.5% for the sum, in-sample caveats apply), so it is not offered.

Known limits (not changed here):
- In-sample: peaks and launch come from the run the look-back scores; 4.86% is not held-out.
- Launch double count: each peak is F / t_measured, so one launch is already inside it. On the rows
  that set the peaks (`gemm_fp8.8192^3`, `copy.1GiB`) the sum counts the launch twice (+0.9%).
- `launch_empty_us` names an empty kernel; a graph-replay floor (#41) may want `launch_us`.
"""

from __future__ import annotations

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.spec_roofline import abstain
from chipcast.schema import Card, Workload
from chipcast.workloads import analytic, bw_field, peak_field


def _measured(card: Card, label: str, value: float | None) -> float:
    if value is None or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{card.chip}: no measured {label} on the card")
    return float(value)


def floor_ms(w: Workload, card: Card) -> float:
    """Sum-form floor time in ms for one call on `card`; ValueError names a missing input."""
    if w.kind == "attn_prefill":
        raise ValueError("attn_prefill: no measured prefill calibration yet (#83)")
    a = analytic(w)
    if a.flops <= 0 and a.bytes <= 0:
        raise ValueError(f"{w.kind} has no FLOPs and no bytes; a floor does not apply")
    if bw_field(w) != "bw":
        raise ValueError(
            f"{w.kind}: no measured {bw_field(w)} bandwidth on the card yet (#83)"
        )
    launch = card.launch_empty_us
    t_launch = _measured(card, "launch.empty", launch and launch.value) * 1e-3
    t_compute = t_memory = 0.0
    if a.flops > 0:
        field = peak_field(w)
        m = getattr(card.peak_tflops, field).measured
        t_compute = a.flops / (_measured(card, field, m and m.value) * 1e12) * 1e3
    if a.bytes > 0:
        m = card.mem_bandwidth_gb_s.measured
        t_memory = a.bytes / (_measured(card, "bandwidth", m and m.value) * 1e9) * 1e3
    return t_launch + max(t_compute, t_memory)


class RooflineFloor:
    name = "roofline_floor"
    tier = "candidate"
    # Reads the TARGET card's measured values: calibrated, never zero_shot (D46-4). `build_records`
    # abstains until the card update PR adds a calibrated freeze path.
    zero_shot_ok = False

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        try:
            point = floor_ms(ctx.workload, ctx.dst_card)
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        return Estimate(point, low, high, basis, notes=("floor form: sum",)), None
