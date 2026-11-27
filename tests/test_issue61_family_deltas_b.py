"""Issue #61 part B, second half: the side-by-side table, its difference column and scope lines.

Assertions carried over from the first two heads of PR #77 (c7d9fef, a4e23cc) where they read
the side-by-side layout. Synthetic rows only; medians worked out by hand."""

from __future__ import annotations

import dataclasses
import functools
import re
import sys

from test_issue61_family_deltas import FAMS, A, B, section, two_predictors, with_held
from test_score import rec

from chipcast import family_deltas
from chipcast.workloads import v1_suites


def test_medians_difference_and_g_by_hand():
    md = section(two_predictors(A, B, FAMS))
    # family f0 holds i = 0, 6, ..., 30: spec_roofline 10,16,...,40 (median 25), wave 5,17,...,65 (35)
    assert "| f0 | 6 | 35.0% | 25.0% | +10.0 |" in md
    # first column is wave_scaling (instr_match differs sorts before same)
    assert re.search(r"\| f5 \| 6 \| 45\.0% \| 30\.0% \| \+15\.0 \|", md)
    assert "most rows in one family: f0, 6 of 36 (17%)" in md
    assert "Scope: 36 of 36 settled rows of this predictor" in md
    assert (
        "#### Side by side: wave_scaling (instr_match differs) and spec_roofline" in md
    )
    assert md == section(two_predictors(A, B, FAMS))  # deterministic


def test_one_workload_label_is_exact():
    fams = FAMS[:35] + ["solo"]
    md = section(two_predictors(A, B, fams))
    assert re.search(r"\| solo \| 1 \(one workload\) \| 75\.0% \| 45\.0% \|", md)
    recs = [
        dataclasses.replace(r, workload_id="other")
        if r.family == "solo" and r.predictor == "wave_scaling"
        else r
        for r in two_predictors(A, B, fams)
    ]
    md = section(recs)  # two workloads: no "one workload", and no difference
    assert re.search(
        r"\| solo \| 1 \(2 workloads\) \| [\d.]+% \| [\d.]+% \| n/a \(different workloads or row counts\) \|",
        md,
    )
    assert "(one workload)" not in md


def test_predictor_missing_for_a_family_gives_plain_text():  # c7d9fef
    recs = two_predictors(A, B, FAMS)
    recs = [r for r in recs if not (r.predictor == "wave_scaling" and r.family == "f1")]
    md = section(recs)
    assert re.search(
        r"\| f1 \| 0/6 \| no rows \| \d+\.\d% \| n/a \(a predictor has no rows\) \|", md
    )
    assert "nan" not in md.lower()


def test_predictor_rows_in_a_hidden_cell_are_said_plainly():
    recs = two_predictors(A, B, FAMS)
    # wave_scaling's 3 copy rows sit in another instr_match cell (not shown)
    cp = functools.partial(rec, kind="copy", family="copy")
    for i in range(3):
        recs.append(cp(300 + i, 5.0, workload_id=f"c{i}", instr_match="same"))
        recs.append(
            cp(
                400 + i,
                7.0,
                workload_id=f"c{i}",
                predictor="wave_scaling",
                instr_match="unknown",
            )
        )
    md = section(recs)
    assert re.search(
        r"\| copy \| 0/3 \| no rows in this cell \| 5\.0% \| n/a \(a predictor has no rows\) \|",
        md,
    )
    assert "no rows |" not in md
    assert "wave_scaling (instr_match differs): median" in md
    assert (
        "Scope: 36 of 39 settled rows of this predictor" in md
    )  # 3 in the hidden cell
    assert "Scope: 39 of 39 settled rows of this predictor" in md
    # the scope line says where the other rows are and whether a table shows them
    assert "instr_match unknown (3 rows, no table here" in md
    assert "tier tables at the top" not in md  # the section says only what it knows
    assert "(same tier, class, slice, kind and mode)" in md


def test_different_row_sets_give_no_difference():
    recs = two_predictors(A, B, FAMS)
    recs = [r for r in recs if r.workload_id != "w0" or r.predictor == "spec_roofline"]
    assert re.search(
        r"\| f0 \| 5/6 \| [\d.]+% \| [\d.]+% \| n/a \(different workloads or row counts\) \|",
        section(recs),
    )


def test_equal_counts_with_different_workloads_give_no_difference():
    recs = two_predictors(A, B, FAMS)
    # one more f0 row each, but a copy of a different workload per predictor
    x = functools.partial(rec, abs_err=100.0, family="f0", freeze_id="b")
    recs.append(x(700, workload_id="w0", predictor="spec_roofline", instr_match="same"))
    recs.append(x(701, workload_id="w6", predictor="wave_scaling"))
    md = section(recs)
    assert re.search(
        r"\| f0 \| 7 \| [\d.]+% \| [\d.]+% \| n/a \(different workloads or row counts\) \|",
        md,
    )
    assert re.search(
        r"\| f1 \| 6 \| [\d.]+% \| [\d.]+% \| \+", md
    )  # others keep theirs


def test_rows_from_different_runs_give_no_difference():
    recs = [
        dataclasses.replace(r, run_id="r1" if r.predictor == "wave_scaling" else "r2")
        for r in two_predictors(A, B, FAMS)
    ]
    assert "| f0 | 6 | 35.0% | 25.0% | n/a (different runs) |" in section(recs)


def test_held_out_row_leaves_the_side_by_side_medians_alone():
    _held, recs = with_held()
    assert "| f0 | 6 | 35.0% | 25.0% | +10.0 |" in section(
        recs
    )  # as without the held row


def test_cells_of_two_suites_are_not_set_side_by_side():
    ids = [w.workload_id for w in v1_suites()[0]["v1x"]]
    recs = [
        dataclasses.replace(r, workload_id=ids[int(r.workload_id[1:])])
        if r.predictor == "wave_scaling"
        else r
        for r in two_predictors(A, B, FAMS)
    ]  # each cell holds one suite, the two cells hold two
    md = section(recs)
    assert "the predictors' cells come from different suites (v0, v1x)" in md
    assert "pools" not in md and "+10.0" not in md and "Difference =" not in md


def test_side_by_side_is_not_built_when_a_table_is_not(monkeypatch):
    from chipcast import family_deltas

    real = family_deltas.score

    def off_by_one(*a, **k):
        cells, dropped = real(*a, **k)
        cells[0].n += 1  # one cell disagrees with its rows
        return cells, dropped

    monkeypatch.setattr(family_deltas, "score", off_by_one)
    md = section(two_predictors(A, B, FAMS))
    assert "Not built: a table above is not built." in md
    assert md.count("difference (pp)") == 1  # only the other heading's pair is built


def test_repeat_runs_stay_out_of_the_side_by_side_table():
    t0 = {"chip": "rtx4090", "chip_tier": "T0", "t_end_tsa": "1"}
    base = two_predictors(A, B, FAMS, freeze_id="a", **t0)
    again = [
        dataclasses.replace(
            r, pred_id=f"{i + 5000:064x}", freeze_id="b", held_out=False, t_end_tsa="2"
        )
        for i, r in enumerate(base)
    ]
    assert "| f0 | 6 | 35.0% | 25.0% | +10.0 |" in section(base + again)


def test_every_table_states_its_family_counts():
    md = section(two_predictors(A, B, FAMS))
    assert (
        "- G for this table: wave_scaling (instr_match differs) has rows in 6 of 21 "
        "families of suite v0; spec_roofline (instr_match same) has rows in 6 of 21 "
        "families of suite v0. The table lists 6 families (those of either)." in md
    )
    recs = [
        r
        for r in two_predictors(A, B, FAMS)
        if r.family != "f1" or r.predictor != "wave_scaling"
    ]
    assert "wave_scaling (instr_match differs) has rows in 5 of 21" in section(recs)


def test_sign_and_unit_are_stated_under_the_table():
    md = section(two_predictors(A, B, FAMS))
    assert (
        "Difference = wave_scaling (instr_match differs) minus spec_roofline "
        "(instr_match same), in percentage points" in md
    )
    assert "unrounded medians and can differ by 0.1 from the printed values" in md


def test_hostile_values_stay_single_line_tokens():
    bad = "f|0\n| x | y |\r`<b>"
    recs = [
        dataclasses.replace(r, family=bad) if r.family == "f0" else r
        for r in two_predictors(A, B, FAMS)
    ]
    md = section(recs)
    assert "\n| x |" not in md and "f|0" not in md and "<b>" not in md
    rows = [x for x in md.splitlines() if x.startswith("| f_0")]
    assert len(rows) == 6 and {x.count("|") for x in rows} == {4, 6}  # no extra pipe
    assert family_deltas._tok("a\nb|c") == "a_b_c" and family_deltas._tok("") == "_"
    assert len(family_deltas._tok("x" * 500)) <= 64


def test_pair_keeps_the_build_time_invariant(monkeypatch):
    real = family_deltas._matches

    # the tables pass; the side-by-side check (called from _pair) finds a difference
    def fake(c, rows):
        return real(c, rows) and sys._getframe(1).f_code.co_name != "_pair"

    monkeypatch.setattr(family_deltas, "_matches", fake)
    md = section(two_predictors(A, B, FAMS))
    assert "Not built: the rows found here differ from the scored cell." in md
    assert "difference (pp)" not in md
