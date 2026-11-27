"""Per-family medians in the report (issue #61, part B). Descriptive only: no test, no verdict.

One table per scored cell, built from the scorer's own rows and shown only if its n, median and
G equal the cell's. Held-out ids are dropped before any value is read and never count.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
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
    "is read from its workload id, so suites sharing ids look alike. Where exactly two "
    "predictors' cells share a heading, a side-by-side table follows; its scope lines say "
    "how many of each predictor's rows sit in other cells."
)
DIFF_NOTE = (
    "Difference = {} minus {}, in percentage points. It is computed from unrounded medians "
    "and can differ by 0.1 from the printed values. It is shown only when the two predictors have the same rows in the family (same chips, "
    "workloads and runs, same number of rows per workload)."
)


def _tok(x) -> str:
    """Every value read from a file is printed through this: one short single-line token."""
    return re.sub(r"[^A-Za-z0-9_.+=-]", "_", str(x))[:64] or "_"


def _pc(x: float) -> str:
    return f"{x:.1f}%"


def _matches(c: Cell, rows: list[Rec]) -> bool:
    """The build-time invariant: the rows found here are the cell's (n, median, family count)."""
    if not rows or len(rows) != c.n:
        return False
    return (
        median([r.abs_pct_error for r in rows]) == c.metrics["mdape_pct"]
        and len({r.family for r in rows}) == c.n_families
    )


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
    heads: dict[tuple, list[tuple]] = defaultdict(list)
    for key in sorted(ok, key=lambda k: (k[:2] + k[3:5] + k[6:], k)):
        heads[key[:2] + key[3:5] + key[6:]].append(key)
    for keys in heads.values():
        tables = [_table(ok[k], groups[k], suite_of, n_fams) for k in keys]
        out += [x for t in tables for x in t]
        if len(keys) == 2 and keys[0][5] != keys[1][5]:
            built = all(t[2].startswith("Suite:") for t in tables)
            out += _pair(keys, groups, suite_of, built, ok, n_fams)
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
    tier, klass, im, sl, kind, pred, mode = map(_tok, c.key)
    name = f"{pred} (instr_match {im})"
    out = [f"### {tier} {klass}, slice {sl}, kind {kind}, {mode}: {name}", ""]
    d: dict[str, list[Rec]] = defaultdict(list)
    for r in rows:
        d[r.family].append(r)
    m = median([r.abs_pct_error for r in rows]) if rows else None
    if not _matches(c, rows):
        return [*out, "Not built: the rows found here differ from the scored cell.", ""]
    suites = sorted({_suite(r, suite_of) for r in rows})
    if len(suites) > 1:
        return [
            *out,
            "Not built: the settled rows of this cell come from more than one suite "
            + f"({', '.join(map(_tok, suites))}) and the cell pools them. No family table over mixed suites.",
            "",
        ]
    suite = _tok(suites[0])
    g = f"G = {len(d)}, the families with rows in this table."
    if suites[0] in n_fams and len(d) < n_fams[suites[0]]:
        g += f" Suite {suite} has {n_fams[suites[0]]} families: {len(d)} of {n_fams[suites[0]]} are here."
    out += [
        f"Suite: {suite}. {g}",
        "",
        "| family | rows | median abs error |",
        "|---|---|---|",
    ]
    for f in sorted(d):
        n = f"{len(d[f])}{' (one row)' if len(d[f]) == 1 else ''}"
        out.append(
            f"| {_tok(f)} | {n} | {_pc(median([r.abs_pct_error for r in d[f]]))} |"
        )
    big = max(sorted(d), key=lambda f: len(d[f]))
    share = f"{len(d[big])} of {len(rows)} ({len(d[big]) / len(rows) * 100:.0f}%)"
    top = f"; most rows in one family: {_tok(big)}, {share}"
    return [*out, "", f"- {name}: median {_pc(m)} over {len(rows)} rows{top}.", ""]


def _suite(r: Rec, suite_of: dict[str, str]) -> str:
    return getattr(r, "suite", "") or suite_of.get(r.workload_id, "v0")


def _pair(keys, groups, suite_of, built: bool, ok, n_fams) -> list[str]:
    """Two predictors' cells of one heading, family by family, with the difference."""
    names = [f"{_tok(k[5])} (instr_match {_tok(k[2])})" for k in keys]
    out = [f"#### Side by side: {names[0]} and {names[1]}", ""]
    sets = [{_suite(r, suite_of) for r in groups[k]} for k in keys]
    if not built:
        return [*out, "Not built: a table above is not built.", ""]
    if sets[0] != sets[1]:
        both = ", ".join(map(_tok, sorted(sets[0] | sets[1])))
        return [
            *out,
            f"Not built: the predictors' cells come from different suites ({both}). "
            + "No family table over mixed suites.",
            "",
        ]
    if not (
        _matches(ok[keys[0]], groups[keys[0]])
        and _matches(ok[keys[1]], groups[keys[1]])
    ):
        return [*out, "Not built: the rows found here differ from the scored cell.", ""]
    suite = next(iter(sets[0]))
    # a predictor's rows of the same tier, class, slice, kind and mode, any instr_match
    near = [
        {g: v for g, v in groups.items() if g[:2] + g[3:] == k[:2] + k[3:]}
        for k in keys
    ]
    per: list[dict[str, list[Rec]]] = [defaultdict(list) for _ in keys]
    for d, k in zip(per, keys, strict=True):
        for r in groups[k]:
            d[r.family].append(r)
    head = [
        "family",
        "rows",
        *[f"median abs error, {n}" for n in names],
        "difference (pp)",
    ]
    out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for f in sorted({f for d in per for f in d}):
        rs = [d.get(f, []) for d in per]
        counts = [len(x) for x in rs]
        n_text = "/".join(map(str, counts)) if len(set(counts)) > 1 else str(counts[0])
        uniq = {(r.chip, r.workload_id) for x in rs for r in x}
        if max(counts) == 1:
            n_text += (
                " (one workload)" if len(uniq) == 1 else f" ({len(uniq)} workloads)"
            )
        meds = [median([r.abs_pct_error for r in x]) if x else None for x in rs]
        # "no rows": none of this family for the predictor in any cell of the heading's kind
        miss = [
            "no rows in this cell"
            if any(r.family == f for v in n.values() for r in v)
            else "no rows"
            for n in near
        ]
        row = [
            _tok(f),
            n_text,
            *[_pc(m) if m is not None else t for m, t in zip(meds, miss, strict=True)],
        ]
        ids = [Counter((r.chip, r.workload_id, r.run_id) for r in x) for x in rs]
        no_run = [Counter((c, w) for c, w, _ in i.elements()) for i in ids]
        if None in meds:
            why = "a predictor has no rows"
        elif ids[0] != ids[1]:
            why = (
                "different runs"
                if no_run[0] == no_run[1]
                else "different workloads or row counts"
            )
        row.append(
            f"n/a ({why})"
            if None in meds or ids[0] != ids[1]
            else f"{meds[0] - meds[1]:+.1f}"
        )
        out.append("| " + " | ".join(row) + " |")
    n_all = n_fams.get(suite)
    of = f" of {n_all} families of suite {_tok(suite)}" if n_all else " families"
    gs = "; ".join(
        f"{n} has rows in {len(d)}{of}" for n, d in zip(names, per, strict=True)
    )
    out += [
        "",
        f"- G for this table: {gs}. The table lists {len({f for d in per for f in d})} families (those of either).",
        "",
    ]
    for n, k, v in zip(names, keys, near, strict=True):
        rows, pool = len(groups[k]), sum(map(len, v.values()))
        other = "; ".join(
            f"instr_match {_tok(g[2])} ({len(x)} rows, "
            + ("table above)" if g in ok else "no table here)")
            for g, x in sorted(v.items())
            if g != k
        )
        out.append(
            f"- {n}: Scope: {rows} of {pool} settled rows of this predictor (same tier, class, slice, "
            f"kind and mode) are in this cell; the other {pool - rows} are in cells with another "
            f"instr_match value or too few rows. {'Those cells: ' + other + '.' if other else 'It has no other cells.'}"
        )
    return [*out, "", DIFF_NOTE.format(*names), ""]
