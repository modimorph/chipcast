"""Issue #7 (review S9 P2-1, P2-2, P2-3, P2-10): scoring with several chips in one tier."""

from __future__ import annotations

import statistics
from collections import defaultdict

from test_score import cell_of, rec

from chipcast.report import MULTI_CHIP_SENTENCE, render_report
from chipcast.score import ONE_CHIP_SENTENCE, cluster_bootstrap_ci, score

CHIPS = ("h100_sxm", "h200")


def _two_chip_rows():
    """6 families, the same 3 errors per family on each of two chips (n = 36)."""
    rows = []
    for ci, chip in enumerate(CHIPS):
        for f in range(6):
            for j in range(3):
                i = ci * 100 + f * 3 + j
                rows.append(rec(i, abs_err=5.0 * (f + 1), family=f"fam{f}", chip=chip))
    return rows


def test_the_same_family_on_two_chips_is_one_cluster_so_the_interval_is_wider():
    cells, _ = score(_two_chip_rows())
    lo, hi = cell_of(cells).metrics["mdape_ci95_pct"]
    # what the old (chip, family) clusters gave: 12 clusters, a narrower interval
    old = defaultdict(list)
    for r in _two_chip_rows():
        old[(r.chip, r.family)].append(r.abs_pct_error)
    olo, ohi = cluster_bootstrap_ci(old, statistics.median)
    assert (olo, ohi) == (10.0, 25.0)
    assert (lo, hi) == (7.5, 27.5)  # 6 family clusters, fixed seed
    assert (hi - lo) / (ohi - olo) > 1.3  # known margin: 20.0 against 15.0
    assert "6 family clusters" in cell_of(cells).metrics["mdape_ci_basis"]


def test_one_chip_interval_is_unchanged_by_clustering_on_family():
    rows = [rec(i, abs_err=float(i + 1), family=f"fam{i % 8}") for i in range(40)]
    cells, _ = score(rows)
    old = defaultdict(list)
    for r in rows:
        old[(r.chip, r.family)].append(r.abs_pct_error)
    assert tuple(cell_of(cells).metrics["mdape_ci95_pct"]) == cluster_bootstrap_ci(
        old, statistics.median
    )


def _pair_rows(chip: str, base: int, n_gemm: int, close_pair: bool):
    """`n_gemm` gemm records on `chip` (geometric measured values, predicted in the right order)
    plus 12 gemv records with equal measured values (all pairs close calls, no counted pair)."""
    rows = []
    for j in range(n_gemm):
        m = 10.0 * 1.5**j
        rows.append(rec(base + j, chip=chip, family=f"fam{j % 6}", measured=m, point=m))
    if close_pair:  # one extra gemm record 1.5% above the last one
        m = 10.0 * 1.5 ** (n_gemm - 1) * 1.015
        rows.append(rec(base + 50, chip=chip, family="fam0", measured=m, point=m))
    for j in range(12):
        rows.append(
            rec(
                base + 60 + j,
                chip=chip,
                kind="gemv",
                family=f"fam{j % 6}",
                measured=100.0,
                point=100.0,
            )
        )
    return rows


def test_twenty_plus_fifteen_pairs_on_two_chips_fails_the_rank_bar():
    rows = _pair_rows("h100_sxm", 0, 6, True) + _pair_rows("h200", 200, 6, False)
    # h100: 7 gemm records = 21 pairs, one close call -> 20 counted; h200: 6 records -> 15 pairs
    cells, dropped = score(rows)
    assert dropped == {}
    c = cell_of(cells)
    by = c.metrics["rank_by_chip"]
    assert by["h100_sxm"]["pairs"] == 20 and by["h200"]["pairs"] == 15
    assert (
        c.metrics["rank_accuracy"]["pairs"] == 35
    )  # the pooled view still reads 35 >= 30
    md, _ = render_report(cells, dropped, title="t")
    t1 = md.split("## T1 Hopper")[1].split("## Rough prior")[0]
    assert "rank accuracy on h100_sxm: 20 pairs" in t1
    assert "rank accuracy on h200: 15 pairs" in t1
    assert "rank bar: NOT MET" in t1 and "h100_sxm 20" in t1 and "h200 15" in t1
    assert "bar >= 80%: pass" not in t1  # no pooled pass


def test_a_rank_bar_is_read_on_each_chip_that_has_thirty_pairs():
    # 8 records per chip: 28 pairs is not enough, 9 records = 36 pairs is
    def chip_rows(chip, base):
        rows = [
            rec(
                base + j,
                chip=chip,
                family=f"fam{j % 6}",
                measured=10.0 * 1.5**j,
                point=10.0 * 1.5**j,
            )
            for j in range(9)
        ]
        rows += [
            rec(
                base + 60 + j,
                chip=chip,
                kind="gemv",
                family=f"fam{j % 6}",
                measured=100.0,
                point=100.0,
            )
            for j in range(12)
        ]
        return rows

    cells, dropped = score(chip_rows("h100_sxm", 0) + chip_rows("h200", 200))
    md, _ = render_report(cells, dropped, title="t")
    t1 = md.split("## T1 Hopper")[1].split("## Rough prior")[0]
    assert (
        "rank accuracy on h100_sxm 100% [" in t1 and "36 pairs: bar >= 80%: pass" in t1
    )
    assert "rank accuracy on h200 100% [" in t1
    assert "NOT MET" not in t1


def test_n_chips_counts_distinct_chips_over_the_cells_of_a_tier():
    rows = [rec(i, family=f"fam{i % 6}") for i in range(40)]
    rows += [
        rec(
            100 + i,
            chip="h200",
            predictor="wave_scaling",
            predictor_tier="candidate",
            family=f"fam{i % 6}",
        )
        for i in range(40)
    ]
    cells, dropped = score(rows)
    assert {c.n_chips for c in cells} == {1}  # every cell holds one chip
    md, js = render_report(cells, dropped, title="t")
    t1 = md.split("## T1 Hopper")[1].split("## Rough prior")[0]
    assert js["n_chips_per_tier"]["T1"] == 2
    assert "n_chips = 2." in t1
    assert MULTI_CHIP_SENTENCE.format(n=2, chips="h100_sxm, h200") in t1
    assert ONE_CHIP_SENTENCE not in t1


def test_k_is_printed_as_a_range_when_freezes_with_different_k_are_pooled():
    rows = [
        rec(
            i,
            family=f"fam{i % 6}",
            transfer_mode="calibrated",
            calib_k=2 if i < 20 else 3,
        )
        for i in range(40)
    ]
    cells, dropped = score(rows)
    m = cell_of(cells, mode="calibrated").metrics
    assert m["k"] == 3 and m["k_range"] == [2, 3]
    md, _ = render_report(cells, dropped, title="t")
    assert "k = 2-3;" in md
