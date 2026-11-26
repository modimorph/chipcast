"""Per-family medians in the report (issue #61, part B). Descriptive only: no test, no verdict.

One table per scored cell, built from the scorer's own rows and shown only if its n, median and
G equal the cell's. Held-out ids are dropped before any value is read and never count.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from chipcast import freeze_order
from chipcast import score as score_module
from chipcast.score import Cell, Rec, _key, is_rough_prior, median, score
from chipcast.workloads import family, v0_workloads, v1_suites

INTRO = (
    "These tables describe the settled rows of each scored cell, family by family. They show "
    "which families carry a cell's number. They are no test, no interval, no ranking and no "
    "threshold. Each table is one predictor's cell; every number is a median over the "
    "settled rows of that cell only, and rows of other cells are not in it. A row is one "
    "workload on one chip. Settled rows here are the rows the scorer counts: invalid "
    "settlements, duplicates and repeat runs are out, as in n. Rough-prior (eff_transfer) "
    "cells are not shown here. Until the records carry their suite (PR #56), a row's suite "
    "is read from its workload id, so suites sharing ids look alike."
)


def _pc(x: float) -> str:
    return f"{x:.1f}%"


def _facts(ids: set[str]) -> tuple[set[str], dict[str, str], dict[str, int]] | None:
    """(held ids, id -> suite, suite -> family count) from the package's generators, or None."""
    try:
        rows = freeze_order.truth()[0]
        held = {i for i in ids if freeze_order.held(rows.get(i) or {"workload_id": i})}
        suites = {"v0": v0_workloads(), **v1_suites()[0]}
        of = {w.workload_id: s for s, ws in suites.items() for w in ws}
        return held, of, {s: len({family(w) for w in ws}) for s, ws in suites.items()}
    except Exception:  # noqa: BLE001  fail closed: if the check cannot run, no row is shown
        return None


def report_section(recs: Iterable[Rec], cells: Iterable[Cell]) -> list[str]:
    """Markdown lines of the section."""
    out = ["", "## Per-family medians (descriptive)", "", INTRO, ""]
    recs = list(recs)
    facts = _facts({r.workload_id for r in recs})  # ids only: no value is read yet
    if facts is None:
        return [*out, "The held-out check could not run, so no row is shown.", ""]
    held, suite_of, n_fams = facts
    limited = {c for x in cells if x.supply_limited for c in x.chips}
    keep = [r for r in recs if r.workload_id not in held]
    ok = {
        c.key: c
        for c in score(keep, supply_limited=limited)[0]
        if c.sufficient and not is_rough_prior(c)
    }
    groups: dict[tuple, list[Rec]] = defaultdict(list)
    # the scorer's own filter, then its two keys
    for r in score_module.split_with_repeats(keep)[0]:
        groups[_key(r, r.kind)].append(r)
        groups[_key(r, "all")].append(r)
    if not ok:
        out.append("No scored cell has settled rows to show here.")
    for key in sorted(ok, key=lambda k: (k[:2] + k[3:5] + k[6:], k)):
        out += _table(ok[key], groups[key], suite_of, n_fams)
    n_held = sum(1 for r in recs if r.workload_id in held)
    if n_held:
        out.append(
            f"{n_held} held-out rows are counted, never shown, and left out above."
        )
        out.append(
            "The tier tables at the top of the report still count them (they score every "
            "loaded row), so a cell there can differ from the same cell here."
        )
    return [*out, ""]


def _table(c: Cell, rows: list[Rec], suite_of, n_fams) -> list[str]:
    tier, klass, im, sl, kind, pred, mode = c.key
    name = f"{pred} (instr_match {im})"
    out = [f"### {tier} {klass}, slice {sl}, kind {kind}, {mode}: {name}", ""]
    d: dict[str, list[Rec]] = defaultdict(list)
    for r in rows:
        d[r.family].append(r)
    m = median([r.abs_pct_error for r in rows]) if rows else None
    if len(rows) != c.n or m != c.metrics["mdape_pct"] or len(d) != c.n_families:
        return [*out, "Not built: the rows found here differ from the scored cell.", ""]
    suites = sorted(
        {getattr(r, "suite", "") or suite_of.get(r.workload_id, "v0") for r in rows}
    )
    if len(suites) > 1:
        return [
            *out,
            "Not built: the settled rows of this cell come from more than one suite "
            + f"({', '.join(suites)}) and the cell pools them. No family table over mixed suites.",
            "",
        ]
    suite = suites[0]
    g = f"G = {len(d)}, the families with rows in this table."
    if suite in n_fams and len(d) < n_fams[suite]:
        g += f" Suite {suite} has {n_fams[suite]} families: {len(d)} of {n_fams[suite]} are here."
    out += [
        f"Suite: {suite}. {g}",
        "",
        "| family | rows | median abs error |",
        "|---|---|---|",
    ]
    for f in sorted(d):
        n = f"{len(d[f])}{' (one row)' if len(d[f]) == 1 else ''}"
        out.append(f"| {f} | {n} | {_pc(median([r.abs_pct_error for r in d[f]]))} |")
    return [*out, "", f"- {name}: median {_pc(m)} over {len(rows)} rows.", ""]
