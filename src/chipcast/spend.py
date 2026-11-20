"""Spend caps and the 4090-first rule (v2 S9, v3 S9 and section 5.4).

`authorize` is the last gate before a rented launch. It refuses when:
- the chip is rented and the run has no `question` that names why that chip is needed
  (principle P1, "4090 first": use the 4090 for everything it can do);
- `estimate = timeout_h x price x safety_factor` is over the per-run cap;
- spent plus estimate is over the day cap or the month cap;
- rented spend (every provider but the own machine) plus the estimate is over the v0.1 cap ($5, the owner, 17 Nov 2026),
  while the cap is in force (it has no end unless `config/budget.yaml` sets `v0_1_until`);
- spent plus estimate reaches `alert_pct` of the month cap and the owner has not said yes.

Money already committed = the `usd` of every `ledger/spend.jsonl` row, plus the estimate of
every `ledger/runs.jsonl` entry that has no spend row yet (an open run counts at its estimate).
An authorized launch appends its entry to `ledger/runs.jsonl` (hash-chained) BEFORE it starts,
so the reaper (v2 section 5.3) knows the run and its `max_end_utc`.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from chipcast.ledger import Ledger, head_bytes
from chipcast.runner_gate import OWN_PROVIDERS, ChipRoute

MIN_QUESTION_CHARS = 20
# The owner's file for the 80% alert: one run id per line, `#` starts a comment. The flag
# `--owner-ok` cannot lift the alert; only a line in this file for that run can (issue #7).
OWNER_OK_FILE = "config/spend_ok.txt"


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
    # Last day (UTC, inclusive) on which the v0.1 cap blocks a launch. None: the cap has no end
    # (the all-time total of rented spend counts). After this day only the month caps apply.
    v0_1_until: dt.date | None = None


def _until(value: Any) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def load_budget(path: Path) -> Budget:
    d = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Budget(
        month_cap_usd=float(d["month_cap_usd"]),
        per_run_cap_usd=float(d["per_run_cap_usd"]),
        day_cap_usd=float(d["day_cap_usd"]),
        alert_pct=float(d["alert_pct"]),
        v0_1_cap_usd=float(d["v0_1_cap_usd"]),
        safety_factor=float(d["safety_factor"]),
        v0_1_until=_until(d.get("v0_1_until")),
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


def pair_runs_and_spend(
    runs: list[dict[str, Any]], spent: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], dict[str, Any] | None]], list[dict[str, Any]]]:
    """Pair each `runs.jsonl` entry with a spend row of its own, one to one (review P0-1).

    Entries and spend rows are paired per run id in file order: the first entry with the first
    spend row, and so on. An entry with no row of its own is open and counts at its estimate,
    even when another entry with the same id was closed. A spend row with no entry left to
    close counts at its `usd`. The old rule ("a spend row exists for this id") let a reused
    run id turn every later launch into a closed run that cost nothing.
    """
    rows_by_id: dict[str, list[dict[str, Any]]] = {}
    for r in spent:
        rows_by_id.setdefault(r["run_id"], []).append(r)
    taken: dict[str, int] = {}
    pairs: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for e in runs:
        rid = e["run_id"]
        i = taken.get(rid, 0)
        rows = rows_by_id.get(rid, [])
        if i < len(rows):
            pairs.append((e, rows[i]))
            taken[rid] = i + 1
        else:
            pairs.append((e, None))
    extra = [r for rid, rows in rows_by_id.items() for r in rows[taken.get(rid, 0) :]]
    return pairs, extra


def committed(led: Ledger) -> list[tuple[dt.datetime, float, str]]:
    """(time, usd, provider) of money spent or reserved. Open runs count at their estimate."""
    runs = _rows(led.path("ledger", "runs.jsonl"))
    spent = _rows(led.path("ledger", "spend.jsonl"))
    pairs, extra = pair_runs_and_spend(runs, spent)
    out: list[tuple[dt.datetime, float, str]] = []
    provider_of: dict[str, str] = {}
    for e in runs:
        provider_of.setdefault(e["run_id"], e["provider"])
    for e, row in pairs:
        if row is not None:
            out.append((_t(row["utc"]), float(row["usd"]), e["provider"]))
        else:
            out.append((_t(e["start_utc"]), float(e["est_usd"]), e["provider"]))
    for r in extra:
        out.append(
            (
                _t(r["utc"]),
                float(r["usd"]),
                provider_of.get(r["run_id"], r.get("provider", "modal")),
            )
        )
    return out


def booked_run_ids(led: Ledger) -> set[str]:
    """Every run id that already has a `runs.jsonl` entry or a `spend.jsonl` row."""
    return {r["run_id"] for r in _rows(led.path("ledger", "runs.jsonl"))} | {
        r["run_id"] for r in _rows(led.path("ledger", "spend.jsonl"))
    }


def _t(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).astimezone(dt.UTC)


def chip_names(route: ChipRoute) -> list[str]:
    """The ways a question may name a chip: its id (`h100_sxm`) or its device name (`H100`)."""
    names = [route.chip]
    for extra in (route.expect_device, (route.modal_gpu or "").rstrip("!")):
        if extra:
            names.append(extra)
    return [n.lower() for n in dict.fromkeys(names)]


def question_names_chip(question: str | None, route: ChipRoute) -> bool:
    """The question contains the chip id or device name (case-insensitive). Filler does not."""
    q = (question or "").lower()
    return any(n in q for n in chip_names(route))


def require_chip_in_question(req: RunRequest, route: ChipRoute) -> None:
    """Raise SpendRefused unless the question names the chip it asks for (review S9 P2-11).

    `check` does not call this one: its length rule is pinned by older tests. The launch path
    (`runners/modal_app.py`) calls it before `check`.
    """
    if not question_names_chip(req.question, route):
        raise SpendRefused(
            f"4090 first: the question for a rented launch must name the chip, as "
            f"{' or '.join(repr(n) for n in chip_names(route))}; got "
            f"{(req.question or '').strip()!r}"
        )


# The files a launch trusts. An agent must not be able to widen a cap, lower a price or approve
# its own run by writing one of them, so a real launch reads them as committed at HEAD
# (review 20 Nov 2026, P1-2).
TRUSTED_CONFIG = (OWNER_OK_FILE, "config/budget.yaml", "config/chips.yaml")


def _is_git_tree(root: Path) -> bool:
    return (root / ".git").exists()


def uncommitted_config(root: Path) -> list[str]:
    """The trusted config files whose working-tree copy is not the copy committed at HEAD.

    A file that exists on one side only differs (an ok file that is not committed, or one that
    was deleted). A root that is not a git work tree reports every file: nothing there is
    committed.
    """
    if not _is_git_tree(root):
        return list(TRUSTED_CONFIG)
    out = []
    for rel in TRUSTED_CONFIG:
        f = root / rel
        work = f.read_bytes() if f.is_file() else None
        if work != head_bytes(root, rel):
            out.append(rel)
    return out


def owner_approved(root: Path, run_id: str) -> bool:
    """True when `<root>/config/spend_ok.txt` lists `run_id` (the owner wrote it, not a flag).

    In a git work tree the file counts only when it is committed at HEAD and the working-tree
    copy is the same bytes: an edit that was never committed does not approve anything. A root
    with no `.git` (a throwaway test folder) reads the file as it is.
    """
    path = root / OWNER_OK_FILE
    if _is_git_tree(root):
        head = head_bytes(root, OWNER_OK_FILE)
        if head is None or not path.is_file() or path.read_bytes() != head:
            return False
        text = head.decode("utf-8", "replace")
    elif path.exists():
        text = path.read_text(encoding="utf-8")
    else:
        return False
    return any(line.split("#", 1)[0].strip() == run_id for line in text.splitlines())


@contextmanager
def spend_lock(led: Ledger) -> Iterator[None]:
    """An exclusive file lock around check + append, so two launches cannot both pass.

    The lock file sits in `runs/` (git-ignored), not in the ledger worktree, which the ledger
    commit stages as a whole.
    """
    lock = led.repo / "runs" / ".spend.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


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
    if req.run_id in booked_run_ids(led):
        raise SpendRefused(
            f"run id {req.run_id!r} is already in the ledger; a run id is used once. "
            "Pick a new --run-id (review P0-1: a reused id hid open runs from the caps)"
        )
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
    cap_in_force = budget.v0_1_until is None or now.date() <= budget.v0_1_until
    if cap_in_force and rented_total + est > budget.v0_1_cap_usd:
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
    """`check`, then append the run to `ledger/runs.jsonl`. Returns the entry.

    Check and append run under one file lock (`spend_lock`): a second launch waits, then sees
    the first one's entry and is checked against it.
    """
    with spend_lock(led):
        return _authorize_locked(led, req, route, budget, now, owner_ok)


def _authorize_locked(
    led: Ledger,
    req: RunRequest,
    route: ChipRoute,
    budget: Budget,
    now: dt.datetime,
    owner_ok: bool,
) -> dict[str, Any]:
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


# ------------------------------------------------------------------ the monthly "spent vs needed" view


def _month_of(text: str) -> str:
    t = _t(text)
    return f"{t.year:04d}-{t.month:02d}"


def summarize(
    led: Ledger, budget: Budget, now: dt.datetime, month: str | None = None
) -> dict[str, Any]:
    """Spend for one month from `ledger/runs.jsonl` and `ledger/spend.jsonl`, plus the caps.

    Money counts the way `check` counts it: a billed run at its `spend.jsonl` amount (dated by
    the spend row), an open run at its estimate (dated by its start). v3 section 5.4: the view
    shows what each run was for ("needed": its question) next to what it cost, and the cap
    appears only as the room that is left, never as a target.
    """
    now = now.astimezone(dt.UTC)
    month = month or f"{now.year:04d}-{now.month:02d}"
    runs = _rows(led.path("ledger", "runs.jsonl"))
    spent = _rows(led.path("ledger", "spend.jsonl"))
    pairs, extra = pair_runs_and_spend(runs, spent)
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    provider_of: dict[str, str] = {}
    for r, b in pairs:
        rid = r["run_id"]
        seen.add(rid)
        provider_of.setdefault(rid, r["provider"])
        when = b["utc"] if b else r["start_utc"]
        entries.append(
            {
                "run_id": rid,
                "chip": r["chip"],
                "provider": r["provider"],
                "question": r.get("question", ""),
                "start_utc": r["start_utc"],
                "est_usd": float(r["est_usd"]),
                "status": "billed" if b else "open",
                "billed_usd": float(b["usd"]) if b else None,
                "counted_usd": float(b["usd"]) if b else float(r["est_usd"]),
                "counted_utc": when,
                "month": _month_of(when),
            }
        )
    for r in (
        extra
    ):  # a spend row with no run entry left still counts (as `committed` counts it)
        entries.append(
            {
                "run_id": r["run_id"],
                "chip": "?",
                "provider": provider_of.get(r["run_id"], r.get("provider", "modal")),
                "question": "(no runs.jsonl entry)"
                if r["run_id"] not in seen
                else "(extra spend row for a closed run)",
                "start_utc": r["utc"],
                "est_usd": 0.0,
                "status": "billed",
                "billed_usd": float(r["usd"]),
                "counted_usd": float(r["usd"]),
                "counted_utc": r["utc"],
                "month": _month_of(r["utc"]),
            }
        )
    in_month = [e for e in entries if e["month"] == month]
    month_usd = sum(e["counted_usd"] for e in in_month)
    day_usd = sum(
        e["counted_usd"] for e in entries if _t(e["counted_utc"]).date() == now.date()
    )
    rented = sum(
        e["counted_usd"] for e in entries if e["provider"] not in OWN_PROVIDERS
    )
    in_force = budget.v0_1_until is None or now.date() <= budget.v0_1_until
    return {
        "month": month,
        "as_of_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "month_usd": round(month_usd, 6),
        "month_billed_usd": round(
            sum(e["billed_usd"] or 0.0 for e in in_month if e["status"] == "billed"), 6
        ),
        "month_open_estimate_usd": round(
            sum(e["est_usd"] for e in in_month if e["status"] == "open"), 6
        ),
        "month_cap_usd": budget.month_cap_usd,
        "month_remaining_usd": round(budget.month_cap_usd - month_usd, 6),
        "day_usd": round(day_usd, 6),
        "day_cap_usd": budget.day_cap_usd,
        "alert_pct": budget.alert_pct,
        "alert_reached": month_usd >= budget.alert_pct / 100.0 * budget.month_cap_usd,
        "rented_total_usd": round(rented, 6),
        "v0_1_cap_usd": budget.v0_1_cap_usd,
        "v0_1_until": budget.v0_1_until.isoformat() if budget.v0_1_until else None,
        "v0_1_in_force": in_force,
        "v0_1_remaining_usd": round(budget.v0_1_cap_usd - rented, 6)
        if in_force
        else None,
        "open_runs": [e for e in entries if e["status"] == "open"],
        "runs_in_month": in_month,
    }


def render_spend(s: dict[str, Any]) -> list[str]:
    """Plain text lines for `chipcast spend` (the report section uses `report_section`)."""
    cap_line = (
        f"v0.1 cap: rented total ${s['rented_total_usd']:.2f} of ${s['v0_1_cap_usd']:.2f}, "
        f"remaining ${s['v0_1_remaining_usd']:.2f}"
        + (f" (until {s['v0_1_until']})" if s["v0_1_until"] else " (no end date)")
        if s["v0_1_in_force"]
        else f"v0.1 cap: not in force since {s['v0_1_until']}; the month caps apply"
    )
    month_line = (
        f"month total: ${s['month_usd']:.2f} (billed ${s['month_billed_usd']:.2f}, "
        f"open estimates ${s['month_open_estimate_usd']:.2f}); month cap ${s['month_cap_usd']:.2f}, "
        f"remaining ${s['month_remaining_usd']:.2f}"
    )
    out = [
        f"spend {s['month']} (as of {s['as_of_utc']})",
        month_line,
        f"today: ${s['day_usd']:.2f} of the ${s['day_cap_usd']:.2f} day cap",
        cap_line,
    ]
    if s["alert_reached"]:
        out.append(
            f"alert: the month total is at or over {s['alert_pct']:g}% of the cap"
        )
    out.append(f"open runs: {len(s['open_runs'])}")
    for e in s["open_runs"]:
        out.append(
            f"  {e['run_id']} {e['chip']} est ${e['est_usd']:.2f} started {e['start_utc']}: "
            f"{e['question']}"
        )
    out.append(f"runs counted in {s['month']}: {len(s['runs_in_month'])}")
    for e in s["runs_in_month"]:
        paid = "open" if e["billed_usd"] is None else f"billed ${e['billed_usd']:.2f}"
        out.append(
            f"  {e['run_id']} {e['chip']} est ${e['est_usd']:.2f} {paid}: {e['question']}"
        )
    return out
