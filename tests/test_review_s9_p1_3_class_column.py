"""Review S9 P1-3: a transferable row and a feature_gap row never look the same in a table."""

from __future__ import annotations

from test_score import rec

from chipcast.report import TABLE_HEAD, render_report
from chipcast.score import score


def test_class_column_separates_transferable_and_feature_gap_rows():
    rows = [
        rec(i, family=f"fam{i % 6}", abs_err=10.0, instr_match="differs")
        for i in range(40)
    ] + [
        rec(
            100 + i,
            family=f"fam{i % 6}",
            abs_err=90.0,
            klass="feature_gap",
            instr_match="differs",
        )
        for i in range(40)
    ]
    cells, dropped = score(rows)
    md, _ = render_report(cells, dropped, title="t")
    t1 = md.split("## T1 Hopper")[1].split("## Rough prior")[0]
    assert "| class |" in TABLE_HEAD
    all_rows = [
        x for x in t1.splitlines() if x.startswith("| spec_roofline | zero_shot |")
    ]
    gap = [x for x in all_rows if "| feature_gap |" in x]
    trans = [x for x in all_rows if "| transferable |" in x]
    assert gap and trans and not set(gap) & set(trans)


def test_rough_prior_table_names_the_chip_tier_of_each_row():
    rows = [
        rec(
            i,
            family=f"fam{i % 6}",
            predictor="eff_transfer",
            slice="in",
            instr_match="same",
            chip_tier="T2",
            chip="b200",
        )
        for i in range(40)
    ]
    cells, dropped = score(rows)
    md, _ = render_report(cells, dropped, title="t")
    rough = md.split("## Rough prior: eff_transfer")[1]
    assert "| tier | predictor |" in rough
    assert any(x.startswith("| T2 | eff_transfer |") for x in rough.splitlines())
