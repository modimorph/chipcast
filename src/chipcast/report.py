"""Markdown and JSON report from scored cells (v3 S9, section 5.5).

Rules the template enforces:
- `n_chips` is printed next to every tier, and the one-chip sentence is fixed text.
- An INSUFFICIENT cell prints its label and nothing else: no percentage, no bar.
- T1 and T2 zero-shot cells appear in two rows (`instr_match` same and differs); neither is hidden.
- A rough prior (frozen tier `rough_prior`, today `eff_transfer`) never appears in a tier table.
  It has its own section with an abstention count.
- `go-bar item 1: FAIL (N target records)` is printed when N settled records on a rented chip
  have no provider-proven order (issue #17).
- Each bar is point + 95% interval + n; `pass (fragile)` when the interval crosses the bar.
- The header sentence about `eff_transfer` is the one from v3 S6.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from chipcast.ledger import Ledger
from chipcast.schema import ROUGH_PRIOR_NAMES
from chipcast.score import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    ONE_CHIP_SENTENCE,
    Cell,
    bar_status,
    headline_cells,
    is_rough_prior,
    load_records,
    order_unproven_count,
    score,
)

EFF_TRANSFER_HEADER = (
    "Outside the slice, the expected error is about 2-3x. That is the default, not an edge case. "
    "In v0.1 most GEMM and attention workloads on H100 and B200 will be out of slice, because the "
    "targets issue `wgmma`/`tcgen05`. The predictor will mostly abstain, and that is correct."
)
TIER_TITLES = {
    "T0": "T0 own machine (calibration source only, never a headline)",
    "T1": "T1 Hopper",
    "T2": "T2 Blackwell",
    "T3": "T3 next generation",
}
# v2 section 5.5: MdAPE bars in percent (zero-shot, calibrated held-out), coverage band, rank bar.
BARS = {
    "T1": {"zero_shot": 20.0, "calibrated": 10.0},
    "T2": {"zero_shot": 25.0, "calibrated": 15.0},
}
COVERAGE_BAND = (0.70, 0.90)
RANK_BAR = 0.80
RANK_MIN_PAIRS = 30


def pct(x: float) -> str:
    return f"{x:.1f}%"


def frac(x: float) -> str:
    return f"{x * 100:.0f}%"


def _row(c: Cell, *, with_tier: bool = False) -> str:
    tier, klass, im, sl, kind, pred, mode = c.key
    lead = f"| {tier} " if with_tier else ""
    head = (
        f"{lead}| {pred} | {mode} | {klass} | {kind} | {im} | {sl} | {c.n} | "
        f"{c.n_families} |"
    )
    if not c.sufficient:
        return f"{head} {c.label} | | | | | | |"
    m = c.metrics
    lo, hi = m["mdape_ci95_pct"]
    cov, rank = m["coverage"], m["rank_accuracy"]
    cov_s = (
        f"{frac(cov['point'])} [{frac(cov['ci95'][0])}, {frac(cov['ci95'][1])}]"
        if cov
        else "n/a"
    )
    rank_s = (
        f"{frac(rank['point'])} [{frac(rank['ci95'][0])}, {frac(rank['ci95'][1])}] ({rank['pairs']} pairs)"
        if rank
        else "n/a"
    )
    k = str(m["k"]) if "k" in m else ""
    return (
        f"{head} {pct(m['mdape_pct'])} [{pct(lo)}, {pct(hi)}] | {pct(m['p90_abs_pct'])} | "
        f"{m['signed_bias_pct']:+.1f}% | {cov_s} | {rank_s} | {m['close_calls']} | {k} |"
    )


TABLE_HEAD = (
    "| predictor | mode | class | kind | instr_match | slice | n | families | MdAPE [95% CI] | P90 | "
    "signed bias | coverage [95% Wilson] | rank accuracy [95% Wilson] | close calls | k |\n"
    "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"
)
# the rough-prior table mixes tiers, so it names the chip tier of every row
TABLE_HEAD_TIER = "| tier " + TABLE_HEAD.replace("|---|", "|---|---|", 1)


def bars_lines(cells: list[Cell], tier: str) -> list[str]:
    """Bar results for the headline cells (class transferable, kind all) of T1 and T2."""
    out: list[str] = []
    bars = BARS.get(tier)
    if not bars:
        return out
    for c in cells:
        _t, klass, im, sl, kind, pred, mode = c.key
        if klass != "transferable" or kind != "all" or mode not in bars:
            continue
        label = f"{pred} {mode} instr_match={im} slice={sl}"
        if not c.sufficient:
            out.append(f"- {label}: {c.label}")
            continue
        m = c.metrics
        lo, hi = m["mdape_ci95_pct"]
        st = bar_status(m["mdape_pct"], lo, hi, bars[mode], at_most=True)
        out.append(
            f"- {label}: MdAPE {pct(m['mdape_pct'])} [{pct(lo)}, {pct(hi)}], n={c.n}: "
            f"bar <= {bars[mode]:g}%: {st}"
        )
        cov = m["coverage"]
        if cov:
            inside = COVERAGE_BAND[0] <= cov["point"] <= COVERAGE_BAND[1]
            st = "fail"
            if inside:
                crosses = (
                    cov["ci95"][0] < COVERAGE_BAND[0]
                    or cov["ci95"][1] > COVERAGE_BAND[1]
                )
                st = "pass (fragile)" if crosses else "pass"
            out.append(
                f"  - coverage {frac(cov['point'])} [{frac(cov['ci95'][0])}, {frac(cov['ci95'][1])}], n={cov['n']}: "
                f"bar 70-90%: {st}"
            )
        rk = m["rank_accuracy"]
        if rk and rk["pairs"] >= RANK_MIN_PAIRS:
            st = bar_status(
                rk["point"], rk["ci95"][0], rk["ci95"][1], RANK_BAR, at_most=False
            )
            out.append(
                f"  - rank accuracy {frac(rk['point'])} [{frac(rk['ci95'][0])}, {frac(rk['ci95'][1])}], "
                f"{rk['pairs']} pairs: bar >= 80%: {st}"
            )
        else:
            out.append(
                f"  - rank accuracy: fewer than {RANK_MIN_PAIRS} pairs with a measured gap of 10% or more; no bar"
            )
    return out


def render_report(
    cells: list[Cell],
    dropped: dict[str, int],
    *,
    title: str,
    abstentions: Iterable[dict[str, Any]] = (),
    order_unproven: int = 0,
) -> tuple[str, dict[str, Any]]:
    abst = list(abstentions)
    by_tier: dict[str, list[Cell]] = defaultdict(list)
    for c in cells:
        by_tier[c.key[0]].append(c)
    lines = [
        f"# {title}",
        "",
        (
            f"Bootstrap: {BOOTSTRAP_RESAMPLES} resamples, seed {BOOTSTRAP_SEED}. "
            "Rank accuracy uses absolute predictions only. Pairs with a measured gap under 10% are "
            "close calls and are excluded from the ranking bar."
        ),
        "",
    ]
    if order_unproven > 0:
        lines += [
            f"go-bar item 1: FAIL ({order_unproven} target records)",
            "",
            (
                "Target records are settled records on a rented chip. For these the provider "
                "did not prove that the run started more than 60 s after the freeze "
                "(order_witness=self, or the order check failed). They are excluded from "
                "scoring and counted above."
            ),
            "",
        ]
    chips_per_tier: dict[str, int] = {}
    for tier in sorted(by_tier):
        tcells = [c for c in by_tier[tier] if not is_rough_prior(c)]
        chips = max((c.n_chips for c in tcells), default=0)
        chips_per_tier[tier] = chips
        lines += [
            f"## {TIER_TITLES.get(tier, tier)}",
            "",
            f"n_chips = {chips}. {ONE_CHIP_SENTENCE}",
            "",
        ]
        if not tcells:
            lines += ["No scored records.", ""]
            continue
        lines += [TABLE_HEAD, *[_row(c) for c in tcells], ""]
        calib = [c for c in tcells if c.sufficient and "calibration_line" in c.metrics]
        for c in calib:
            lines.append(
                f"- {c.key[5]} calibrated ({c.key[4]}): k = {c.metrics['k']}; {c.metrics['calibration_line']}."
            )
        close = sum(
            c.metrics["close_calls"]
            for c in tcells
            if c.sufficient and c.key[4] == "all"
        )
        lines += [
            f"- close calls (measured gap under 10%): {close} pairs, excluded from the ranking bar.",
            "",
        ]
        bl = bars_lines(tcells, tier)
        if bl:
            lines += ["Bars (point, 95% interval, n):", *bl, ""]
    eff = [c for c in cells if is_rough_prior(c) and c.key[3] == "in"]
    reasons = Counter(
        r.split(":")[0]
        for a in abst
        if a.get("predictor") in ROUGH_PRIOR_NAMES
        for r in a.get("reasons", [])
    )
    n_abst = sum(1 for a in abst if a.get("predictor") in ROUGH_PRIOR_NAMES)
    lines += [
        "## Rough prior: eff_transfer",
        "",
        EFF_TRANSFER_HEADER,
        "",
        f"Abstentions: {n_abst}"
        + (
            f" ({', '.join(f'{k}: {v}' for k, v in sorted(reasons.items()))})"
            if reasons
            else ""
        )
        + ".",
        "In-slice records only. This table never enters a tier headline.",
        "",
    ]
    lines += (
        [TABLE_HEAD_TIER, *[_row(c, with_tier=True) for c in eff], ""]
        if eff
        else ["No in-slice eff_transfer records.", ""]
    )
    if dropped:
        lines += [
            "## Excluded records",
            "",
            *[f"- {v} x {k}" for k, v in sorted(dropped.items())],
            "",
        ]
    md = "\n".join(lines).rstrip() + "\n"
    js = {
        "title": title,
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "n_chips_per_tier": chips_per_tier,
        "one_chip_sentence": ONE_CHIP_SENTENCE,
        "cells": [c.as_dict() for c in cells],
        "headline_cells": [c.as_dict() for c in headline_cells(cells)],
        "eff_transfer_abstentions": n_abst,
        "go_bar_item_1": {
            "status": "FAIL" if order_unproven > 0 else "no unproven target records",
            "unproven_target_records": order_unproven,
        },
        "excluded": dropped,
    }
    return md, js


def write_report(led: Ledger, name: str, title: str) -> tuple[Path, Path]:
    """Score the whole ledger and write `reports/<name>.md` and `.json` in the ledger worktree."""
    recs = load_records(led)
    cells, dropped = score(recs)
    ab_path = led.path("ledger", "abstentions.jsonl")
    abst = (
        [json.loads(x) for x in ab_path.read_text().splitlines() if x]
        if ab_path.exists()
        else []
    )
    md, js = render_report(
        cells,
        dropped,
        title=title,
        abstentions=abst,
        order_unproven=order_unproven_count(recs),
    )
    out = led.path("reports")
    out.mkdir(parents=True, exist_ok=True)
    mp, jp = out / f"{name}.md", out / f"{name}.json"
    mp.write_text(md, encoding="utf-8")
    jp.write_text(json.dumps(js, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return mp, jp
