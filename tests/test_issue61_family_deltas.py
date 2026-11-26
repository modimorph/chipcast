"""Issue #61 part B: per-family medians. Synthetic rows only; medians worked out by hand.

The held-out id comes from the package's generator; it is never run, predicted or measured."""

from __future__ import annotations

import dataclasses
import functools
import re

from ledger_support import World
from test_score import rec

from chipcast import family_deltas, freeze_order, report
from chipcast import score as score_module
from chipcast.family_deltas import report_section
from chipcast.score import Rec, score
from chipcast.workloads import family, v0_workloads, v1_suites


@dataclasses.dataclass(frozen=True)
class SuiteRec(Rec):
    suite: str = "v0"


def section(recs, **kw) -> str:
    cells, _ = score(recs, **kw)
    return "\n".join(report_section(recs, cells))


def two_predictors(errs_a, errs_b, fams, start=0, **over):
    """Same workloads for two predictors; one family per entry of `fams`, errors in order."""
    out = []
    for i, (ea, eb, f) in enumerate(zip(errs_a, errs_b, fams, strict=True), start):
        base = dict(family=f, workload_id=f"w{i}", pred_id=f"{i:064x}", **over)
        out.append(
            rec(i, abs_err=ea, predictor="spec_roofline", instr_match="same", **base)
        )
        base["pred_id"] = f"{i + 1000:064x}"
        out.append(rec(i + 1000, abs_err=eb, predictor="wave_scaling", **base))
    return out


FAMS = [f"f{i % 6}" for i in range(36)]
A = [10.0 + i for i in range(36)]
B = [5.0 + 2 * i for i in range(36)]


def with_held():
    """The two predictors plus one held-out wave_scaling row in family f0."""
    held = min(freeze_order.truth()[1])
    x = rec(900, 1e6, "f0", workload_id=held, predictor="wave_scaling")
    return held, [*two_predictors(A, B, FAMS), x]


def test_medians_and_g_by_hand():
    md = section(two_predictors(A, B, FAMS))
    # family f0 holds i = 0, 6, ..., 30: spec_roofline 10,16,...,40 (median 25), wave 5,17,...,65 (35)
    assert "Suite: v0. G = 6, the families with rows in this table." in md
    # 21 by the code's own count
    assert "Suite v0 has 21 families: 6 of 21 are here." in md
    assert "| f0 | 6 | 35.0% |\n" in md and "| f0 | 6 | 25.0% |\n" in md
    # wave_scaling's table comes first (instr_match differs sorts before same)
    assert md.index("| f5 | 6 | 45.0% |") < md.index("| f5 | 6 | 30.0% |")
    assert "- wave_scaling (instr_match differs): median 40.0% over 36 rows" in md
    assert "kind all, zero_shot: spec_roofline (instr_match same)" in md  # c7d9fef
    assert md == section(two_predictors(A, B, FAMS))  # deterministic


def test_no_verdict_words():
    md = section(two_predictors(A, B, FAMS)).lower()
    # "ranking" appears only in the sentence that says there is none
    assert not re.search(
        r"better|worse|wins|significant|p-value|pass|fail|rank",
        md.replace("no ranking", ""),
    )


def test_one_row_label_is_exact():
    md = section(two_predictors(A, B, FAMS[:35] + ["solo"]))
    assert "| solo | 1 (one row) | 75.0% |" in md
    assert "| solo | 1 (one row) | 45.0% |" in md
    assert "| f0 | 6 | 35.0% |" in md  # a family with more rows carries no label


def test_predictor_missing_for_a_family_gives_plain_text():  # restored from c7d9fef
    recs = two_predictors(A, B, FAMS)
    recs = [r for r in recs if not (r.predictor == "wave_scaling" and r.family == "f1")]
    md = section(recs)
    # f1 only in spec_roofline's two tables (kind gemm, kind all)
    assert "nan" not in md.lower() and md.count("| f1 | 6 |") == 2
    assert "G = 5, the families with rows in this table." in md
    assert "Suite v0 has 21 families: 5 of 21 are here." in md
    nan = rec(500, abs_err=float("nan"), workload_id="x")  # the c7d9fef NaN fixture
    assert "nan" not in section([*two_predictors(A, B, FAMS), nan]).lower()


def test_zero_rows_and_empty_cells():
    for recs in ([], two_predictors(A[:3], B[:3], FAMS[:3])):  # 3 rows: INSUFFICIENT
        md = section(recs)
        assert "No scored cell has settled rows to show here." in md
        assert "Traceback" not in md and "G =" not in md


def test_non_finite_values_are_never_shown(monkeypatch):
    # the NaN sits in a new family of a shown cell, where it would print as "nan%"
    nan = rec(500, float("nan"), "fnan", workload_id="x", predictor="wave_scaling")
    recs = [*two_predictors(A, B, FAMS), nan]
    md = section(recs)
    assert "nan" not in md.lower() and "inf" not in md.lower()
    # with the finite check off the same input shows it, so the assertion above has teeth
    monkeypatch.setattr(score_module, "_finite", lambda r: True)
    assert "nan%" in section(recs)


def test_held_out_rows_are_counted_never_shown():
    held, recs = with_held()
    md = section(recs)
    assert held not in md and "1000000" not in md
    assert "1 held-out rows are counted, never shown, and left out above." in md
    assert "| f0 | 6 | 35.0% |\n" in md  # the median as without the held row


def test_a_held_out_row_is_decided_before_any_value_is_read():
    class Spy:  # a held id and nothing else: any other attribute read fails the test
        workload_id = min(freeze_order.truth()[1])

        def __getattr__(self, name):
            raise AssertionError(f"read {name} of a held-out row")

    md = "\n".join(report_section([Spy(), *two_predictors(A, B, FAMS)], []))
    assert "1 held-out rows are counted" in md


def test_a_held_out_row_never_makes_a_cell_sufficient():
    held = min(freeze_order.truth()[1])
    recs = [rec(i, 10.0 + i, family=f"f{i % 6}") for i in range(29)]  # INSUFFICIENT
    recs.append(rec(99, 100.0, workload_id=held, family="f0"))
    cells, _ = score(recs)
    assert any(c.sufficient for c in cells)  # the headline cell counts all 30 rows
    md = "\n".join(report_section(recs, cells))
    assert "No scored cell has settled rows to show here." in md and "G =" not in md
    assert "1 held-out rows are counted" in md
    assert "The tier tables at the top of the report still count them" in md


def test_check_failing_means_no_row_shown(monkeypatch):
    monkeypatch.setattr(freeze_order, "truth", lambda: 1 / 0)
    md = section(two_predictors(A, B, FAMS))
    assert "no row is shown" in md and "G =" not in md


def test_a_table_over_mixed_suites_is_refused():
    x = next(w.workload_id for w in v1_suites()[0]["v1x"])
    assert x not in freeze_order.truth()[1]
    recs = two_predictors(A, B, FAMS)  # suite v0: the table is built
    assert "Suite: v0." in section(recs) and "Not built" not in section(recs)
    mixed = [
        dataclasses.replace(r, workload_id=x) if r.workload_id == "w0" else r
        for r in recs
    ]  # the id alone puts these rows in suite v1x
    md = section(mixed)
    assert "more than one suite (v0, v1x)" in md and "| f0 |" not in md
    both = [SuiteRec(**{**dataclasses.asdict(r), "suite": "v1z"}) for r in recs[:4]]
    assert "more than one suite (v0, v1z)" in section(recs[4:] + both)


def test_each_cell_keeps_its_own_suite():
    ids = [w.workload_id for w in v1_suites()[0]["v1x"]]
    recs = [
        dataclasses.replace(r, workload_id=ids[int(r.workload_id[1:])])
        if r.predictor == "wave_scaling"
        else r
        for r in two_predictors(A, B, FAMS)
    ]  # each cell holds one suite, the two cells hold two
    md = section(recs)
    assert "Suite: v1x." in md and "Suite: v0." in md and "pools" not in md


def test_build_report_has_the_section_after_the_old_ones():
    w = World()
    md, _js = report.build_report(w.led, "t")
    assert "## Per-family medians (descriptive)" in md
    assert md.index("## Per-family medians") < md.index("## Provenance")
    assert "No scored cell has settled rows to show here." in md


def tables_match_cells(recs) -> int:
    """Each shown table: its rows sum to the cell's n, its families are the cell's G, and the
    median over its rows is the cell's median. Returns the cells seen."""
    md, seen = section(recs), 0
    for c in score(recs)[0]:
        if not c.sufficient:
            continue
        k, name = c.key, f"{c.key[5]} (instr_match {c.key[2]})"
        title = f"### {k[0]} {k[1]}, slice {k[3]}, kind {k[4]}, {k[6]}: {name}\n"
        block = md.split(title)[1].split("\n#")[0]  # up to the next heading
        _, _, *rows = [
            x.strip("| ").split(" | ") for x in block.splitlines() if x[:1] == "|"
        ]
        counts = [int(r[1].split(" ")[0]) for r in rows]
        assert sum(counts) == c.n and len(counts) == c.n_families
        assert f"{name}: median {c.metrics['mdape_pct']:.1f}% over {c.n} rows" in block
        seen += 1
    return seen


def test_tables_hold_exactly_the_rows_the_scorer_counts():
    # T0 rows from freeze a, then each again from freeze b, not held out (a repeat run), one
    # later settlement, one second prediction in a freeze and one invalid row: score drops all
    t0 = {"chip": "rtx4090", "chip_tier": "T0", "t_end_tsa": "1"}
    base = two_predictors(A, B, FAMS, freeze_id="a", **t0)
    rp = dataclasses.replace
    recs = base + [
        rp(r, pred_id=f"{i + 5000:064x}", freeze_id="b", held_out=False, t_end_tsa="2")
        for i, r in enumerate(base)
    ]
    recs = [
        rp(r, abs_pct_error=90.0 + i % 7) if i >= 72 else r for i, r in enumerate(recs)
    ]
    recs += [rp(base[0], t_end_tsa="3", abs_pct_error=99.0)]
    recs += [rp(base[1], pred_id=f"{9001:064x}", t_end_tsa="3", abs_pct_error=99.0)]
    recs += [rp(base[2], pred_id=f"{9002:064x}", freeze_id="c", ok=False)]
    assert score(recs)[1]  # the scorer did drop rows
    assert tables_match_cells(recs) == 4
    md = section(recs)
    assert "| f0 | 6 | 35.0% |\n" in md and "99.0" not in md


def test_tables_match_cells_on_real_shaped_rows():
    # the shape of ledger 9061859 with made-up errors: the 56 v0 ids on two chips; on T1 an
    # invalid run before the valid one, on T0 a second loop that is not held out
    out = []
    for i, w in enumerate(v0_workloads()):
        for j, p in enumerate(("spec_roofline", "wave_scaling")):
            im = "differs" if j and w.kind == "gemm" else "same"
            e = (i * 37 + j * 11) % 97 + 0.5
            f = functools.partial(
                rec, abs_err=e, family=family(w), workload_id=w.workload_id
            )
            f = functools.partial(f, kind=w.kind, predictor=p, instr_match=im)
            n = 4 * i + 2 * j
            out += [f(n, ok=False, freeze_id="h", t_end_tsa="1")]
            out += [f(n, freeze_id="h", t_end_tsa="2")]
            t0 = functools.partial(f, chip="rtx4090", chip_tier="T0")
            out += [t0(n + 1, freeze_id="t1", t_end_tsa="1")]
            out += [t0(n + 10**6, freeze_id="t2", held_out=False, t_end_tsa="3")]
    assert tables_match_cells(out) == 8


def test_a_table_that_disagrees_with_its_cell_is_not_shown(monkeypatch):
    real = family_deltas.score

    def off_by_one(*a, **k):
        cells, dropped = real(*a, **k)
        for c in cells:
            c.n += 1
        return cells, dropped

    monkeypatch.setattr(family_deltas, "score", off_by_one)
    md = section(two_predictors(A, B, FAMS))
    assert "Not built: the rows found here differ from the scored cell" in md
    assert "| f0 |" not in md and "G =" not in md and "median 25.0%" not in md


def test_scope_text_names_its_limits():
    md = section(two_predictors(A, B, FAMS))
    assert "PR #56" in md and "repeat runs are out, as in n" in md
    assert "rows of other cells are not in it" in md
