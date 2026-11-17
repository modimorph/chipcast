"""P1 rough prior: source-chip efficiency x target roofline. Never a default, never a headline.

`e = t_roofline_src / t_measured_src`, `t_target = t_roofline_target / e`, only for workloads
that pass all four slice preconditions. Outside the slice it ABSTAINS (it writes no
prediction). The interval is never narrower than +-25%, even with history, because the
published in-slice bound (Nishizawa, P90 23.7%) came from a stronger method.
The generation prior (Bekman table) is removed on purpose (v3 section 4.1).

Expected result, printed in the report header: outside the slice the error is about 2-3x,
and in v0.1 most GEMM and attention workloads on H100 and B200 are outside it, because the
targets issue `wgmma` or `tcgen05`. The predictor will mostly abstain, and that is correct.
"""

from __future__ import annotations

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.preconditions import evaluate
from chipcast.predictors.spec_roofline import abstain, roofline_ms

MIN_INTERVAL_REL = 0.25


class EffTransfer:
    name = "eff_transfer"
    tier = "rough_prior"

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        pre = evaluate(ctx.workload, ctx.src_card, ctx.dst_card, ctx.src_obs)
        if not pre.in_slice:
            return None, Abstention(
                workload_id=ctx.workload.workload_id,
                predictor=self.name,
                chip=ctx.dst_card.chip,
                failed_checks=pre.failed,
                reasons=pre.reasons,
            )
        assert ctx.src_obs is not None  # in slice implies a source measurement
        try:
            t_roof_src = roofline_ms(ctx.workload, ctx.src_card)
            t_roof_dst = roofline_ms(ctx.workload, ctx.dst_card)
        except ValueError as e:
            return None, abstain(self.name, ctx, str(e))
        eff = t_roof_src / ctx.src_obs.value_ms
        if eff > 1.0:
            return None, abstain(
                self.name,
                ctx,
                f"source efficiency {eff:.2f} is above 1: the source spec is not a ceiling",
                check="efficiency",
            )
        point = t_roof_dst / eff
        low, high, basis = band(
            point, ctx.log_errors, ctx.dst_card.arch, min_rel=MIN_INTERVAL_REL
        )
        return Estimate(point, low, high, basis, (f"eff={eff:.4f}",)), None
