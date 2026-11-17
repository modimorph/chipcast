"""Prediction intervals (80%, v2 S6).

With 10 or more settled log-errors for the (predictor, kind, tier), the interval is the
empirical 10th to 90th percentile of ln(measured / predicted). With fewer it is a fixed
band, labelled `assumed`: +-25% for Ada and Hopper targets, +-35% for Blackwell targets.
An unknown target arch gets the wider band (fail closed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_EMPIRICAL = 10
BAND_ADA_HOPPER = 0.25
BAND_BLACKWELL = 0.35
BLACKWELL_ARCHS = {"sm_100", "sm_103"}
ADA_HOPPER_ARCHS = {"sm_89", "sm_90"}


def fixed_band(dst_arch: str) -> float:
    return BAND_ADA_HOPPER if dst_arch in ADA_HOPPER_ARCHS else BAND_BLACKWELL


def quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolation quantile (same rule as numpy's default)."""
    if not sorted_vals:
        raise ValueError("quantile of nothing")
    pos = q * (len(sorted_vals) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def band(
    point: float,
    log_errors: tuple[float, ...] | list[float],
    dst_arch: str,
    min_rel: float = 0.0,
) -> tuple[float, float, str]:
    """Return (low, high, basis). `min_rel` widens the band to at least +-min_rel."""
    if point <= 0 or not math.isfinite(point):
        raise ValueError("point must be positive and finite")
    errs = sorted(e for e in log_errors if math.isfinite(e))
    if len(errs) >= MIN_EMPIRICAL:
        low = point * math.exp(quantile(errs, 0.10))
        high = point * math.exp(quantile(errs, 0.90))
        basis = "empirical"
    else:
        b = fixed_band(dst_arch)
        low, high, basis = point * (1 - b), point * (1 + b), "assumed"
    low = min(low, point, point * (1 - min_rel))
    high = max(high, point, point * (1 + min_rel))
    return low, high, basis


@dataclass(frozen=True)
class ErrorRow:
    predictor: str
    kind: str
    tier: str
    settled_utc: str  # `YYYY-MM-DDTHH:MM:SSZ`; strings of this form sort by time
    log_error: float


def select_errors(
    rows: list[ErrorRow], predictor: str, kind: str, tier: str, cutoff_utc: str
) -> tuple[float, ...]:
    """Only rows settled strictly before the cutoff (a record never informs its own freeze)."""
    return tuple(
        r.log_error
        for r in rows
        if r.predictor == predictor
        and r.kind == kind
        and r.tier == tier
        and r.settled_utc < cutoff_utc
    )
