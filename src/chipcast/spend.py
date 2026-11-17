"""Spend caps and the 4090-first rule (v2 S9, v3 S9 and section 5.4).

`authorize` is the last gate before a rented launch. It refuses when:
- the chip is rented and the run has no `question` that names why that chip is needed
  (principle P1, "4090 first": use the 4090 for everything it can do);
- `estimate = timeout_h x price x safety_factor` is over the per-run cap;
- spent plus estimate is over the day cap or the month cap;
- rented spend (every provider but the own machine) plus the estimate is over the v0.1 cap ($5, the owner, 17 Nov 2026);
- spent plus estimate reaches `alert_pct` of the month cap and the owner has not said yes.

Money already committed = the `usd` of every `ledger/spend.jsonl` row, plus the estimate of
every `ledger/runs.jsonl` entry that has no spend row yet (an open run counts at its estimate).
An authorized launch appends its entry to `ledger/runs.jsonl` (hash-chained) BEFORE it starts,
so the reaper (v2 section 5.3) knows the run and its `max_end_utc`.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from chipcast.ledger import Ledger
from chipcast.runner_gate import OWN_PROVIDERS, ChipRoute

MIN_QUESTION_CHARS = 20


class SpendRefused(Exception):
    """A launch was refused. The message says which rule and the numbers."""


@dataclass(frozen=True)
class Budget:
    month_cap_usd: float
    per_run_cap_usd: float
    day_cap_usd: float
    alert_pct: float
    v0_1_cap_usd: float
    safety_factor: float


def load_budget(path: Path) -> Budget:
    d = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Budget(
        month_cap_usd=float(d["month_cap_usd"]),
        per_run_cap_usd=float(d["per_run_cap_usd"]),
        day_cap_usd=float(d["day_cap_usd"]),
        alert_pct=float(d["alert_pct"]),
        v0_1_cap_usd=float(d["v0_1_cap_usd"]),
        safety_factor=float(d["safety_factor"]),
    )


def estimate_usd(
    timeout_s: float, price_per_hour_usd: float, safety_factor: float
) -> float:
    """`timeout_h x price x safety_factor` (v2 S9)."""
    return timeout_s / 3600.0 * price_per_hour_usd * safety_factor


@dataclass(frozen=True)
class RunRequest:
    run_id: str
    freeze_id: str
    chip: str
    question: str | None
    timeout_s: float


def _rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def committed(led: Ledger) -> list[tuple[dt.datetime, float, str]]:
    """(time, usd, provider) of money spent or reserved. Open runs count at their estimate."""
    runs = _rows(led.path("ledger", "runs.jsonl"))
    spent = _rows(led.path("ledger", "spend.jsonl"))
    closed = {r["run_id"] for r in spent}
    out: list[tuple[dt.datetime, float, str]] = []
    provider_of = {r["run_id"]: r["provider"] for r in runs}
    for r in spent:
        out.append(
            (
                _t(r["utc"]),
                float(r["usd"]),
                provider_of.get(r["run_id"], r.get("provider", "modal")),
            )
        )
    for r in runs:
        if r["run_id"] not in closed:
            out.append((_t(r["start_utc"]), float(r["est_usd"]), r["provider"]))
    return out


def _t(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).astimezone(dt.UTC)


def check(
    led: Ledger,
    req: RunRequest,
    route: ChipRoute,
    budget: Budget,
    now: dt.datetime,
    *,
    owner_ok: bool = False,
) -> float:
    """Return the estimate in USD, or raise SpendRefused. Writes nothing."""
    if route.chip != req.chip:
        raise SpendRefused(f"route is for {route.chip}, request for {req.chip}")
    if route.provider in OWN_PROVIDERS:
        return 0.0  # only the own machine costs nothing; every other provider string is rented
    q = (req.question or "").strip()
    if len(q) < MIN_QUESTION_CHARS:
        raise SpendRefused(
            f"4090 first: a rented launch on {req.chip} needs a `question` (at least "
            f"{MIN_QUESTION_CHARS} characters) that names why this chip is needed; got {q!r}"
        )
    est = estimate_usd(req.timeout_s, route.price_per_hour_usd, budget.safety_factor)
    if est > budget.per_run_cap_usd:
        raise SpendRefused(
            f"estimate ${est:.2f} is over the per-run cap ${budget.per_run_cap_usd:.2f}"
        )
    rows = committed(led)
    now = now.astimezone(dt.UTC)
    day = sum(usd for t, usd, _ in rows if t.date() == now.date())
    month = sum(usd for t, usd, _ in rows if (t.year, t.month) == (now.year, now.month))
    rented_total = sum(usd for _, usd, p in rows if p not in OWN_PROVIDERS)
    if day + est > budget.day_cap_usd:
        raise SpendRefused(
            f"day spend ${day:.2f} + estimate ${est:.2f} is over the day cap ${budget.day_cap_usd:.2f}"
        )
    if month + est > budget.month_cap_usd:
        raise SpendRefused(
            f"month spend ${month:.2f} + estimate ${est:.2f} is over the month cap ${budget.month_cap_usd:.2f}"
        )
    # The owner's $5 (17 Nov 2026) was for Modal; no other rented provider is approved, so every
    # rented provider counts against the same cap.
    if rented_total + est > budget.v0_1_cap_usd:
        raise SpendRefused(
            f"rented total ${rented_total:.2f} + estimate ${est:.2f} is over the v0.1 cap ${budget.v0_1_cap_usd:.2f} (the owner, 17 Nov 2026)"
        )
    if month + est >= budget.alert_pct / 100.0 * budget.month_cap_usd and not owner_ok:
        raise SpendRefused(
            f"month spend ${month:.2f} + estimate ${est:.2f} reaches {budget.alert_pct:g}% of the month cap: stop and ask the owner"
        )
    return est


def authorize(
    led: Ledger,
    req: RunRequest,
    route: ChipRoute,
    budget: Budget,
    now: dt.datetime,
    *,
    owner_ok: bool = False,
) -> dict[str, Any]:
    """`check`, then append the run to `ledger/runs.jsonl`. Returns the entry."""
    est = check(led, req, route, budget, now, owner_ok=owner_ok)
    start = now.astimezone(dt.UTC)
    entry = {
        "run_id": req.run_id,
        "freeze_id": req.freeze_id,
        "chip": req.chip,
        "provider": route.provider,
        "question": (req.question or "").strip(),
        "start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "timeout_s": req.timeout_s,
        "est_usd": round(est, 6),
        # the reaper kills anything still running 15 minutes after this (v2 section 5.3)
        "max_end_utc": (start + dt.timedelta(seconds=req.timeout_s + 900)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }
    led.append("runs.jsonl", entry)
    return entry


def record_spend(
    led: Ledger, run_id: str, usd: float, now: dt.datetime, note: str
) -> dict[str, Any]:
    """Close a run with its cost (an estimate until the provider bill is read; say so in `note`)."""
    if usd < 0:
        raise SpendRefused("spend cannot be negative")
    if not any(r["run_id"] == run_id for r in _rows(led.path("ledger", "runs.jsonl"))):
        raise SpendRefused(f"run {run_id} has no runs.jsonl entry")
    return led.append(
        "spend.jsonl",
        {
            "run_id": run_id,
            "usd": round(usd, 6),
            "utc": now.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "note": note,
        },
    )
