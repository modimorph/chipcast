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

import datetime as dt
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from chipcast import family_deltas, kernel_sanity, prereg
from chipcast import score as score_module
from chipcast.ledger import Ledger, LedgerError
from chipcast.schema import ROUGH_PRIOR_NAMES, sha256_hex
from chipcast.score import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    MIN_N,
    ONE_CHIP_SENTENCE,
    Cell,
    Rec,
    bar_status,
    headline_cells,
    is_rough_prior,
    load_records_counted,
    median,
    order_unproven_count,
    score,
    split_with_repeats,
)
from chipcast.spend import load_budget, summarize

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
SUPPLY_LABEL = "(insufficient supply)"
# The rank interval is a Wilson interval over pairs. Pairs share records, so it is too narrow
# (review S9 P2-8): the number carries this label wherever it is printed.
RANK_WILSON_NOTE = "Wilson over pairs, optimistic"
MULTI_CHIP_SENTENCE = (
    "These intervals are over workload families, pooled over {n} chips ({chips}). "
    "They are not intervals over chips."
)


# The residual of go-bar item 1 (issue #17, owner decision of 20 Nov 2026, option 1). One fixed
# sentence, printed in every report and pinned by a test; the README carries the same words.
MODAL_RESIDUAL_SENTENCE = (
    "Residual risk of the order proof: the provider time shows that a Modal app with the "
    "frozen name started after the freeze, but Modal signs nothing, so a dishonest author "
    "could start an empty app with that name and run the real job elsewhere first."
)


LEDGER_INPUT_GLOBS = (
    "ledger/settled.jsonl",
    "ledger/abstentions.jsonl",
    "ledger/measurements/**/*.jsonl",
    "ledger/manifests/*.json",
    "ledger/predictions/**/*.json",
    "ledger/bars/*.json",
)


def ledger_inputs_sha256(root: Path) -> str:
    """sha256 over `<path>\\0<file sha256>\\n` lines, in sorted path order, of the input files."""
    paths = sorted({p for g in LEDGER_INPUT_GLOBS for p in root.glob(g) if p.is_file()})
    rows = (
        f"{p.relative_to(root).as_posix()}\0{sha256_hex(p.read_bytes())}\n"
        for p in paths
    )
    return sha256_hex("".join(rows).encode("utf-8"))


def provenance(led: Ledger) -> dict[str, str | None]:
    """The three pins of a report. The commit gets `+dirty` when tracked `src/` files differ."""
    try:
        commit = led._git(["rev-parse", "HEAD"], led.repo)
        if led._git(["status", "--porcelain", "-uno", "--", "src"], led.repo):
            commit += "+dirty"
    except LedgerError:
        commit = None
    return {
        "chipcast_commit": commit,
        "scorer_sha256": sha256_hex(Path(score_module.__file__).read_bytes()),
        "ledger_inputs_sha256": ledger_inputs_sha256(led.root),
    }


def pct(x: float) -> str:
    return f"{x:.1f}%"


def frac(x: float) -> str:
    return f"{x * 100:.0f}%"


def _supply_used(c: Cell) -> bool:
    """The relaxed n >= 20 of a supply-limited chip was the reason this cell is scored."""
    return c.supply_limited and c.sufficient and c.n < MIN_N


def _k_text(m: dict[str, Any]) -> str:
    """`k` as one number, or a range when the cell pools freezes with different k."""
    if "k" not in m:
        return ""
    lo, hi = m.get("k_range", [m["k"], m["k"]])
    return str(hi) if lo == hi else f"{lo}-{hi}"


def _row(c: Cell, *, with_tier: bool = False) -> str:
    tier, klass, im, sl, kind, pred, mode = c.key
    lead = f"| {tier} " if with_tier else ""
    n_text = f"{c.n} {SUPPLY_LABEL}" if _supply_used(c) else str(c.n)
    head = (
        f"{lead}| {pred} | {mode} | {klass} | {kind} | {im} | {sl} | {n_text} | "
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
        f"{frac(rank['point'])} [{frac(rank['ci95'][0])}, {frac(rank['ci95'][1])}] "
        f"({rank['pairs']} pairs; {RANK_WILSON_NOTE})"
        if rank
        else "n/a"
    )
    k = _k_text(m)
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
        tag = f" {SUPPLY_LABEL}" if _supply_used(c) else ""
        lo, hi = m["mdape_ci95_pct"]
        st = bar_status(m["mdape_pct"], lo, hi, bars[mode], at_most=True)
        out.append(
            f"- {label}: MdAPE {pct(m['mdape_pct'])} [{pct(lo)}, {pct(hi)}], n={c.n}: "
            f"bar <= {bars[mode]:g}%: {st}{tag}"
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
                f"bar 70-90%: {st}{tag}"
            )
        out += _rank_lines(c, tag)
    return out


def _rank_lines(c: Cell, tag: str) -> list[str]:
    """The rank bar of one cell. One chip: one line. Several chips: one line per chip, because
    go-bar item 7 needs 30 pairs on EACH chip (review S9 P2-2); pooled pairs prove nothing."""
    m = c.metrics
    by_chip = m.get("rank_by_chip") or {}
    if len(c.chips) > 1 and by_chip:
        out: list[str] = []
        short: list[str] = []
        for chip, v in by_chip.items():
            if v["pairs"] >= RANK_MIN_PAIRS:
                lo, hi = v["ci95"]
                st = bar_status(v["point"], lo, hi, RANK_BAR, at_most=False)
                out.append(
                    f"  - rank accuracy on {chip} {frac(v['point'])} [{frac(lo)}, {frac(hi)}], "
                    f"{v['pairs']} pairs: bar >= 80%: {st} ({RANK_WILSON_NOTE}){tag}"
                )
            else:
                short.append(f"{chip} {v['pairs']}")
                out.append(
                    f"  - rank accuracy on {chip}: {v['pairs']} pairs with a measured gap of 10% "
                    f"or more (need {RANK_MIN_PAIRS}); no bar"
                )
        if short:
            out.append(
                f"  - rank bar: NOT MET, fewer than {RANK_MIN_PAIRS} pairs on each of: "
                + ", ".join(short)
            )
        return out
    rk = m["rank_accuracy"]
    if rk and rk["pairs"] >= RANK_MIN_PAIRS:
        st = bar_status(
            rk["point"], rk["ci95"][0], rk["ci95"][1], RANK_BAR, at_most=False
        )
        line = (
            f"  - rank accuracy {frac(rk['point'])} [{frac(rk['ci95'][0])}, {frac(rk['ci95'][1])}], "
            f"{rk['pairs']} pairs: bar >= 80%: {st} ({RANK_WILSON_NOTE}){tag}"
        )
        return [line]
    return [
        f"  - rank accuracy: fewer than {RANK_MIN_PAIRS} pairs with a measured gap of 10% or more; no bar"
    ]


def spend_section(s: dict[str, Any]) -> list[str]:
    """The monthly "spent vs needed" section (v3 section 5.4). The cap is shown only as the room
    that is left under a ceiling; the table pairs each run's question (what was needed) with
    its estimate and its billed amount."""
    out = [
        "## Spend: spent vs needed",
        "",
        (
            f"{s['month']}: ${s['month_usd']:.2f} counted (billed ${s['month_billed_usd']:.2f}, "
            f"open run estimates ${s['month_open_estimate_usd']:.2f}). Unspent money is not a "
            f"target. The month ceiling is ${s['month_cap_usd']:.2f}, room left "
            f"${s['month_remaining_usd']:.2f}."
        ),
        "",
    ]
    if s["v0_1_in_force"]:
        cap_text = (
            f"v0.1 cap: rented total ${s['rented_total_usd']:.2f} of ${s['v0_1_cap_usd']:.2f}, "
            f"room left ${s['v0_1_remaining_usd']:.2f}."
        )
        out += [cap_text, ""]
    else:
        out += [f"v0.1 cap: not in force since {s['v0_1_until']}.", ""]
    runs = s["runs_in_month"]
    if not runs:
        return [*out, "No rented run is counted in this month.", ""]
    out += [
        "| run | chip | needed (the question) | estimate | billed |",
        "|---|---|---|---|---|",
    ]
    for e in runs:
        billed = (
            "open (not billed yet)"
            if e["billed_usd"] is None
            else f"${e['billed_usd']:.2f}"
        )
        question = str(e["question"]).replace("|", "/")
        out.append(
            f"| {e['run_id']} | {e['chip']} | {question} | ${e['est_usd']:.2f} | {billed} |"
        )
    return [*out, ""]


REPEAT_HEADER = (
    "Records whose chip+workload was measured before their freeze (N2: not held out) and whose "
    "(predictor, mode, workload, chip) is already scored from another freeze. They are repeat "
    "measurements, not new predictions: never in n, never in a cell, no interval. The median "
    "error below is descriptive only (lead decision 20 Nov 2026)."
)


def repeat_rows(repeats: Iterable[Rec]) -> list[dict[str, Any]]:
    """One row per (chip, run, predictor, mode) of the repeat records: count and median error."""
    groups: dict[tuple[str, str, str, str, str], list[Rec]] = defaultdict(list)
    for r in repeats:
        groups[(r.chip, r.chip_tier, r.run_id, r.predictor, r.transfer_mode)].append(r)
    return [
        {
            "chip": chip,
            "tier": tier,
            "run_id": run,
            "predictor": pred,
            "transfer_mode": mode,
            "records": len(rs),
            "median_abs_pct_error_descriptive": median([r.abs_pct_error for r in rs]),
        }
        for (chip, tier, run, pred, mode), rs in sorted(groups.items())
    ]


def repeat_section(rows: list[dict[str, Any]]) -> list[str]:
    out = [
        "## Repeat runs, not held out (not in n)",
        "",
        REPEAT_HEADER,
        "",
        "| chip | tier | run | predictor | mode | records | median abs error (descriptive) |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in rows:
        out.append(
            f"| {d['chip']} | {d['tier']} | {d['run_id']} | {d['predictor']} | "
            f"{d['transfer_mode']} | {d['records']} | "
            f"{pct(d['median_abs_pct_error_descriptive'])} |"
        )
    return [*out, ""]


def noise_floor_section(res: dict[str, Any], label: str, note: str = "") -> list[str]:
    """Markdown lines for one `noise_floor.compare` result (issue #62). Pure; no ledger access."""
    out = [
        f"## Run-to-run gap: {label}",
        "",
        (
            f"n = {res['n']} workloads in {res['n_families']} families. Median gap "
            f"{pct(res['median_gap'] * 100)}, P90 {pct(res['p90_gap'] * 100)}, max "
            f"{pct(res['max_gap'] * 100)}. Median signed gap "
            f"{res['median_signed'] * 100:+.2f}%. One pair: no interval."
        ),
        "",
        f"Unpaired ids: only in a: {res['only_a']}, only in b: {res['only_b']}.",
    ]
    if res.get("excluded"):
        out[-1] += (
            f" Excluded (not finite or not positive): {', '.join(res['excluded'])}."
        )
    if note:
        out += ["", note]
    over = res["over"]
    out += ["", f"Workloads over {res['over_threshold'] * 100:.0f}%: {len(over)}."]
    if over:
        out += ["", "| id | family | a (ms) | b (ms) | gap |", "|---|---|---|---|---|"]
        out += [
            f"| {r['workload_id']} | {r['family']} | {r['a']:.6g} | {r['b']:.6g} | "
            f"{pct(r['gap'] * 100)} |"
            for r in over
        ]
    return [*out, ""]


def control_drift_section(
    res: dict[str, Any], label: str, floor: float, flagged: bool
) -> list[str]:
    verdict = "FLAG: drift over the noise floor" if flagged else "no flag"
    out = [
        f"## Control drift: {label}",
        "",
        (
            f"{verdict}. Drift (median control gap, start vs end) "
            f"{res['median_gap'] * 100:.3f}%, noise floor {floor * 100:.3f}%. "
            f"n = {res['n']} of {len(res['control'])} control rows, P90 "
            f"{res['p90_gap'] * 100:.3f}%, max {res['max_gap'] * 100:.3f}%, median signed "
            f"{res['median_signed'] * 100:+.3f}%."
        ),
    ]
    if res["method_mismatch"]:
        out += [
            "",
            f"Timed by different methods, dropped: {', '.join(res['method_mismatch'])}.",
        ]
    if res["missing"]:
        out += ["", f"Missing from a pass: {', '.join(res['missing'])}."]
    return [*out, ""]


def render_report(
    cells: list[Cell],
    dropped: dict[str, int],
    *,
    title: str,
    abstentions: Iterable[dict[str, Any]] = (),
    order_unproven: int = 0,
    spend: dict[str, Any] | None = None,
    repeats: Iterable[Rec] = (),
) -> tuple[str, dict[str, Any]]:
    abst = list(abstentions)
    rep_rows = repeat_rows(repeats)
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
    lines += [MODAL_RESIDUAL_SENTENCE, ""]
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
        # distinct chips over every cell of the tier (review S9 P2-3); a cell built without
        # a chip list (an older caller) falls back to its own count
        chip_names = sorted({ch for c in tcells for ch in c.chips})
        chips = len(chip_names) or max((c.n_chips for c in tcells), default=0)
        chips_per_tier[tier] = chips
        sentence = (
            ONE_CHIP_SENTENCE
            if chips <= 1
            else MULTI_CHIP_SENTENCE.format(n=chips, chips=", ".join(chip_names))
        )
        lines += [
            f"## {TIER_TITLES.get(tier, tier)}",
            "",
            f"n_chips = {chips}. {sentence}",
            "",
        ]
        if not tcells:
            lines += ["No scored records.", ""]
            continue
        lines += [TABLE_HEAD, *[_row(c) for c in tcells], ""]
        calib = [c for c in tcells if c.sufficient and "calibration_line" in c.metrics]
        for c in calib:
            lines.append(
                f"- {c.key[5]} calibrated ({c.key[4]}): k = {_k_text(c.metrics)}; {c.metrics['calibration_line']}."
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
    if spend is not None:
        lines += spend_section(spend)
    if rep_rows:
        lines += repeat_section(rep_rows)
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
            "residual": MODAL_RESIDUAL_SENTENCE,
        },
        "excluded": dropped,
    }
    if rep_rows:
        js["repeat_runs_not_held_out"] = rep_rows
    if spend is not None:
        js["spend"] = spend
    return md, js


def _kernel_sanity_text(led: Ledger) -> str:
    """The kernel sanity section; "" when the ledger has no measurements folder (issue #64)."""
    if not (root := led.path("ledger", "measurements")).is_dir():
        return ""
    lines = kernel_sanity.read_jsonl_dir(root)
    return "\n" + "\n".join(kernel_sanity.report_section(lines, led.repo / "cards")[1])


def build_report(
    led: Ledger,
    title: str,
    *,
    supply_limited: Iterable[str] = (),
    now: dt.datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    """Score the whole ledger and render the report. Writes nothing.

    `supply_limited` names chips that may use n >= 20 (only `b300` is honoured); their cells carry
    the label "(insufficient supply)". Rows the loader refused are counted under "Excluded
    records". The spend section appears when the repo has `config/budget.yaml`.
    """
    recs, refused = load_records_counted(led)
    cells, dropped = score(recs, supply_limited=supply_limited, prior_dropped=refused)
    ab_path = led.path("ledger", "abstentions.jsonl")
    abst = (
        [json.loads(x) for x in ab_path.read_text().splitlines() if x]
        if ab_path.exists()
        else []
    )
    budget_path = led.repo / "config" / "budget.yaml"
    spend = (
        summarize(led, load_budget(budget_path), now or dt.datetime.now(dt.UTC))
        if budget_path.exists()
        else None
    )
    md, js = render_report(
        cells,
        dropped,
        title=title,
        abstentions=abst,
        order_unproven=order_unproven_count(recs),
        spend=spend,
        repeats=split_with_repeats(recs)[2],
    )
    bar_lines, bar_rows = prereg.report_section(led.root, recs)
    md += "\n" + "\n".join(bar_lines)
    md += _kernel_sanity_text(led)
    md += "\n".join(family_deltas.report_section(recs, cells))
    pins = provenance(led)
    md += "\n## Provenance\n\n" + "".join(f"- `{k}`: `{v}`\n" for k, v in pins.items())
    return md, {**js, **pins, "preregistered_bars": bar_rows}


def write_report(
    led: Ledger,
    name: str,
    title: str,
    *,
    supply_limited: Iterable[str] = (),
    now: dt.datetime | None = None,
) -> tuple[Path, Path]:
    """`build_report`, then write `reports/<name>.md` and `.json` in the ledger worktree."""
    md, js = build_report(led, title, supply_limited=supply_limited, now=now)
    out = led.path("reports")
    out.mkdir(parents=True, exist_ok=True)
    mp, jp = out / f"{name}.md", out / f"{name}.json"
    mp.write_text(md, encoding="utf-8")
    jp.write_text(json.dumps(js, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return mp, jp
