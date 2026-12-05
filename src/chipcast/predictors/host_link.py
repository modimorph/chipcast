"""Candidate `host_link`: a copy_h2d row takes bytes / the host profile's measured H2D rate for its mode (issue #83); other kinds and hosts without a profile abstain."""

from __future__ import annotations

from chipcast.hosts import Host
from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.spec_roofline import abstain
from chipcast.workloads import analytic


class HostLink:
    name = "host_link"
    tier = "candidate"

    def __init__(self, host: Host | None) -> None:
        self.host = host

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        w = ctx.workload
        if w.kind != "copy_h2d":
            return None, abstain(
                self.name, ctx, f"{w.kind}: host_link covers copy_h2d only"
            )
        if self.host is None or self.host.chip != ctx.dst_card.chip:
            return None, abstain(
                self.name, ctx, f"no host profile for {ctx.dst_card.chip}"
            )
        rates = self.host.h2d_gb_s
        gb_s = rates.pinned if w.params["pinned"] else rates.pageable
        point = analytic(w).bytes / (gb_s * 1e9) * 1e3
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        note = f"host {self.host.host} {self.host.lane} gen{self.host.link_gen} x{self.host.link_width}"
        return Estimate(point, low, high, basis, notes=(note,)), None
