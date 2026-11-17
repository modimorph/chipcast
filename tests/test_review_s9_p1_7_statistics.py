"""Review S9 P1-7: tests that fail on a wrong statistic.

Each test below fails on one mutant: record-level bootstrap, signed bias taken from the absolute
error, a flipped bias sign, and 200 instead of 2000 resamples.
"""

from __future__ import annotations

import inspect
import itertools
import statistics

import pytest
from test_score import cell_of, rec

from chipcast.report import render_report
from chipcast.score import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    cluster_bootstrap_ci,
    quantile,
    score,
)

FAMILY_VALUES = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]


def six_identical_families():
    """6 families x 5 records, identical inside a family: 30 records, 6 clusters."""
    return [
        rec(5 * f + j, abs_err=v, family=f"fam{f}")
        for f, v in enumerate(FAMILY_VALUES)
        for j in range(5)
    ]


def exact_cluster_interval():
    """All 6**6 resamples of whole families, enumerated; the median of 5 copies each."""
    dist = sorted(
        statistics.median([FAMILY_VALUES[i] for i in idx for _ in range(5)])
        for idx in itertools.product(range(6), repeat=6)
    )
    return quantile(dist, 0.025), quantile(dist, 0.975)


def test_cluster_interval_equals_the_hand_enumerated_one():
    lo, hi = exact_cluster_interval()
    assert (lo, hi) == (7.5, 27.5)  # the enumeration itself, written out
    clusters = {("c", f"f{i}"): [v] * 5 for i, v in enumerate(FAMILY_VALUES)}
    got = cluster_bootstrap_ci(clusters, statistics.median)
    assert got == pytest.approx((lo, hi))


def test_cluster_interval_is_wider_than_the_record_level_interval():
    clusters = {("c", f"f{i}"): [v] * 5 for i, v in enumerate(FAMILY_VALUES)}
    flat = {i: [v] for i, v in enumerate(x for vs in clusters.values() for x in vs)}
    c_lo, c_hi = cluster_bootstrap_ci(clusters, statistics.median)
    r_lo, r_hi = cluster_bootstrap_ci(flat, statistics.median)
    assert (c_hi - c_lo) - (r_hi - r_lo) >= 5.0  # 20.0 against 10.0


def test_the_cell_uses_the_cluster_interval_not_a_record_level_one():
    cells, _ = score(six_identical_families())
    c = cell_of(cells)
    assert c.sufficient and c.n == 30 and c.n_families == 6
    lo, hi = c.metrics["mdape_ci95_pct"]
    assert (lo, hi) == pytest.approx((7.5, 27.5))  # record-level would give 12.5, 22.5
    assert c.metrics["mdape_pct"] == 17.5


def mixed_sign_records():
    # signed errors -20 .. +9 (30 records, 6 families); the bias is NOT the abs-error median
    return [
        rec(
            i,
            family=f"fam{i % 6}",
            signed_pct_error=float(i - 20),
            abs_err=abs(float(i - 20)),
        )
        for i in range(30)
    ]


def test_signed_bias_is_the_median_of_signed_errors_not_of_absolute_errors():
    rows = mixed_sign_records()
    want_bias = statistics.median([r.signed_pct_error for r in rows])
    want_abs = statistics.median([r.abs_pct_error for r in rows])
    assert (want_bias, want_abs) == (
        -5.5,
        7.5,
    )  # hand check: they differ in value and sign
    m = cell_of(score(rows)[0]).metrics
    assert m["signed_bias_pct"] == want_bias
    assert m["mdape_pct"] == want_abs


def test_underprediction_gives_a_negative_bias_and_overprediction_a_positive_one():
    under = [
        rec(i, family=f"fam{i % 6}", signed_pct_error=-20.0, abs_err=20.0)
        for i in range(30)
    ]
    over = [
        rec(i, family=f"fam{i % 6}", signed_pct_error=+20.0, abs_err=20.0)
        for i in range(30)
    ]
    assert cell_of(score(under)[0]).metrics["signed_bias_pct"] == -20.0
    assert cell_of(score(over)[0]).metrics["signed_bias_pct"] == 20.0


def test_the_bootstrap_uses_2000_resamples_and_says_so():
    assert BOOTSTRAP_RESAMPLES == 2000 and BOOTSTRAP_SEED == 20261117
    default = inspect.signature(cluster_bootstrap_ci).parameters["resamples"].default
    assert default == 2000
    cells, dropped = score(six_identical_families())
    assert "2000 resamples" in cell_of(cells).metrics["mdape_ci_basis"]
    md, js = render_report(cells, dropped, title="t")
    assert "Bootstrap: 2000 resamples, seed 20261117" in md
    assert js["bootstrap"] == {"resamples": 2000, "seed": 20261117}
