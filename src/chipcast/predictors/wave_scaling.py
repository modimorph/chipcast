"""P2 candidate: wave scaling of a measured source time (roofline variant).

Adapted from geoffxy/habitat@5f01e523a1dc30dbfbaaa39cf4880a534c7781a2
(analyzer/habitat/analysis/wave_scaling/{roofline,resimplified,common}.py, Apache-2.0).
Changes from upstream:
- FLOPs and bytes come from the workload's shape (`workloads.analytic`), not Nsight metrics.
- Habitat scales compute time by (clock ratio x SM ratio) of one FP32 peak. We use the ratio
  of the cards' dense tensor peaks for the workload's dtype, which already contains SM count,
  clock and per-SM tensor throughput. Boost clocks are null on most of our cards.
- Habitat's special case for a kernel that fills no wave on either device is dropped. A
  workload with fewer than 4 waves is marked slice=out by `preconditions` instead.
- Gamma (0 compute bound, 1 memory bound) interpolates against the TARGET ridge point only,
  exactly as upstream: gamma = 1 - 0.5 I/R for I <= R, else 0.5 R/I.
- `resimplified_ms` is upstream's simpler variant (bandwidth ratio only), kept as an ablation.
Habitat's own paper reports 42.5-64.9% error outside its slice: this is a rough prior.
"""

from __future__ import annotations

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.spec_roofline import abstain, card_number
from chipcast.schema import Card, Workload
from chipcast.workloads import analytic, bw_field, peak_field


def gamma_for(w: Workload, dst: Card) -> float:
    """Memory-boundness in [0, 1] from analytic intensity against the target ridge."""
    a = analytic(w)
    if a.flops <= 0 and a.bytes <= 0:
        raise ValueError(
            f"{w.kind} has no FLOPs and no bytes; wave scaling does not apply"
        )
    if a.flops <= 0:
        return 1.0
    if a.bytes <= 0:
        return 0.0
    intensity = a.flops / a.bytes
    ridge = card_number(dst, peak_field(w)) * 1e12 / (card_number(dst, "bw") * 1e9)
    g = 1.0 - 0.5 * intensity / ridge if intensity <= ridge else 0.5 * ridge / intensity
    assert 0.0 <= g <= 1.0
    return g


def wave_scaling_ms(t_src_ms: float, w: Workload, src: Card, dst: Card) -> float:
    g = gamma_for(w, dst)
    bw_factor = card_number(src, bw_field(w)) / card_number(dst, bw_field(w))
    if analytic(w).flops > 0:
        compute_factor = card_number(src, peak_field(w)) / card_number(
            dst, peak_field(w)
        )
    else:
        compute_factor = 1.0  # unused: gamma is 1 for a workload with no FLOPs
    return t_src_ms * bw_factor**g * compute_factor ** (1.0 - g)


def resimplified_ms(
    t_src_ms: float, src: Card, dst: Card, fills_a_wave: bool = True
) -> float:
    """Upstream `resimplified`: time x bandwidth ratio; a tiny kernel keeps its time."""
    if not fills_a_wave:
        return t_src_ms
    return t_src_ms * card_number(src, "bw") / card_number(dst, "bw")


class WaveScaling:
    name = "wave_scaling"
    tier = "candidate"

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        if ctx.src_obs is None:
            return None, abstain(
                self.name, ctx, "no source measurement for this workload"
            )
        try:
            point = wave_scaling_ms(
                ctx.src_obs.value_ms, ctx.workload, ctx.src_card, ctx.dst_card
            )
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        return Estimate(point, low, high, basis), None
