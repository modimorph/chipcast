"""Predictor protocol and the value types predictors exchange (v2 S6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from chipcast.schema import Card, Kernel, Workload, _Strict


@dataclass(frozen=True)
class Observation:
    """One measurement on the source chip: median time in ms plus the traced kernels."""

    workload_id: str
    chip: str
    value_ms: float
    kernels: tuple[Kernel, ...] = ()


@dataclass(frozen=True)
class Context:
    workload: Workload
    src_card: Card
    dst_card: Card
    src_obs: Observation | None
    # signed log errors ln(measured / predicted) of settled records older than the cutoff,
    # already selected for this (predictor, kind, tier). Empty: fixed bands apply.
    log_errors: tuple[float, ...] = ()


@dataclass(frozen=True)
class Estimate:
    point: float  # ms
    low: float
    high: float
    interval_basis: str  # "empirical" or "assumed"
    notes: tuple[str, ...] = field(default_factory=tuple)


class Abstention(_Strict):
    """A predictor declined to predict. Written to `ledger/abstentions.jsonl`."""

    workload_id: str
    predictor: str
    chip: str
    failed_checks: list[str]
    reasons: list[str]


class Predictor(Protocol):
    name: str
    tier: str

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        """Return an estimate, or an abstention. Exactly one of the two is set."""
        ...
