"""`chipcast try` library (issue #65, part A): exact test, verdicts, abstention, chip scope, refusals."""

import math
import random
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from chipcast import try_loop as tl
from chipcast.freeze_order import truth
from chipcast.workloads import v0_workloads

IDS, NULL_SEEDS, NULL_IMPROVED = [v0_workloads()[0].workload_id], 300, 7  # 2.3%


def mk(g, per=4, step=1):
    return [
        tl.Row("h100_sxm", f"w{f}.{i}", f"f{f}", "gemm", 100.0 + i * step, (), "r1")
        for f in range(g)
        for i in range(per)
    ]


def times(k):
    return lambda r: r.measured * k


def noisy(seed, sd=0.01):
    rng, memo = random.Random(seed), {}
    return lambda r: memo.setdefault(r.wid, r.measured * 0.7 * (1 + rng.gauss(0, sd)))


def gaming():  # baseline APE 50; candidate +20 pp on each ".0" row, -60 pp on each ".1" row
    return (
        mk(6, 2, 0),
        lambda r: 150.0,
        lambda r: 130.0 if r.wid.endswith(".0") else 210.0,
    )


def half(f):  # answers only the ".0" rows
    return lambda r: f(r) if r.wid.endswith(".0") else None


def show(res, chip=None):
    return tl.render(res, ("a", "b"), IDS, chip)


def cap(n, p, conf=0.999):  # smallest k with P(Binomial(n, p) <= k) >= conf
    cdf = 0.0
    for k in range(n + 1):
        cdf += math.comb(n, k) * p**k * (1 - p) ** (n - k)
        if cdf >= conf:
            return k


def test_exact_p_matches_the_issue_table():
    assert tl.exact_p([1] * 6) == pytest.approx(2 / 64)
    assert tl.exact_p([1] * 5 + [-1]) == pytest.approx(0.21875)
    assert tl.exact_p([1] * 7 + [-1]) == pytest.approx(0.0703, abs=1e-4)
    assert tl.exact_p([0.0] * 9) == 1.0
    assert tl.exact_p([1] * 5 + [1e-10]) == pytest.approx(2 / 64)  # tie margin is tight
    assert 2 / 2**tl.MIN_G <= tl.ALPHA < 2 / 2 ** (tl.MIN_G - 1)


def test_planted_improvement_regression_insufficient():
    assert tl.evaluate(mk(12), times(0.7), times(0.9))["verdict"] == "IMPROVED"
    assert tl.evaluate(mk(12), times(0.9), times(0.7))["verdict"] == "REGRESSED"
    r = tl.evaluate(mk(5), times(0.7), times(0.9))  # perfect signal, but 2/2^5 > 0.05
    assert (r["verdict"], r["p"], r["p_min"]) == ("INSUFFICIENT", None, 2 / 32)


def test_null_false_improved_count_and_identical_candidate():
    """Criterion: under a true null, false IMPROVED <= 2.5% (the review: 118/5000 on real rows, 95% upper
    bound 2.82%); an identical candidate gives p = 1 and NOT SHOWN. Here: NULL_SEEDS fixed seeds, an
    exact count, and the bound: a true 2.5% rate stays within cap() with probability 99.9%."""
    rows, base = mk(8, per=3), noisy(1000, sd=0)
    got = Counter(
        tl.evaluate(rows, base, noisy(s))["verdict"] for s in range(NULL_SEEDS)
    )
    assert got["IMPROVED"] == NULL_IMPROVED <= cap(NULL_SEEDS, 0.025), got
    same = tl.evaluate(rows, base, base)
    assert (same["p"], same["verdict"]) == (1.0, "NOT SHOWN")


def test_abstaining_cannot_flip_the_verdict():
    rows, base, full = gaming()
    a, b = tl.evaluate(rows, base, full), tl.evaluate(rows, base, half(full))
    assert (a["verdict"], round(a["effect"])) == ("REGRESSED", -20)
    assert (b["verdict"], b["cand_abstained"]) == ("INCOMPARABLE", 6)
    assert b["effect"] is None and b["p"] is None
    skip = lambda r: r.wid == "w0.0"
    both = tl.evaluate(
        rows, lambda r: None if skip(r) else 150.0, lambda r: None if skip(r) else 130.0
    )
    assert (both["both_abstained"], both["verdict"]) == (1, "IMPROVED")


def test_incomparable_and_insufficient_print_no_effect_and_no_p():
    rows, base, full = gaming()
    out = show(tl.evaluate(rows, base, half(full)))
    ins = show(tl.evaluate(mk(5), times(0.7), times(0.9)))
    for o in (out, ins):
        assert "effect: withheld" in o
        assert not any(x in o for x in ("effect +", "p = ", "0.031"))


def test_a_baseline_that_abstains_still_improves_and_the_count_says_so():
    rows, base, full = gaming()
    r = tl.evaluate(rows, half(base), full)
    assert (r["verdict"], r["base_only"]) == ("IMPROVED", 6)
    assert "baseline abstained on 6 rows the candidate answered" in show(r)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1.0, 0.0, True])
def test_bad_predictions_are_one_line_errors(bad):
    with pytest.raises(tl.TryError, match="not a finite positive time"):
        tl.evaluate(mk(3), times(0.7), lambda r: bad)


@pytest.mark.parametrize(
    "pred, meas", [(1e306, 100.0), (1e299, 1e-300), (1e-300, 100.0)]
)
def test_absurd_scores_are_refused_not_scored(pred, meas):
    rows = [replace(r, measured=meas) for r in mk(8)]
    for base, cand in ((times(1), lambda r: pred), (lambda r: pred, times(1))):
        with pytest.raises(tl.TryError, match="within 1e6x of the measured"):
            tl.evaluate(rows, base, cand)


@pytest.mark.parametrize("rows, cand", [(mk(8), lambda r: None), ([], times(0.9))])
def test_zero_pairs_never_gives_a_verdict(rows, cand):
    with pytest.raises(tl.TryError, match="no pairs"):
        tl.evaluate(rows, times(0.7), cand)


def test_predict_fn_builds_real_contexts():
    repo, wid = Path(__file__).resolve().parents[1], v0_workloads()[0].workload_id
    rows = [tl.Row(c, wid, "f", "gemm", 1.0) for c in ("h100_sxm", "rtx4090")]
    assert all(tl.predict_fn("spec_roofline", repo, rows)(r) > 0 for r in rows)
    w = tl.predict_fn("wave_scaling", repo, rows)
    assert w(rows[0]) > 0 and w(rows[1]) is None  # never the 4090 row's own answer


@pytest.fixture
def cmp(monkeypatch):
    """`compare` on synthetic rows: `cmp(rows, cand, chip)`; the loader and the predictors are stubs."""

    def run(rows, cand=times(0.9), chip=None):  # noqa: B008
        run.loads += 1
        monkeypatch.setattr(tl, "load_rows", lambda led, ids: rows)
        monkeypatch.setattr(
            tl, "predict_fn", lambda n, *a: times(0.7) if n == "spec_roofline" else cand
        )
        return tl.compare(None, "spec_roofline", "wave_scaling", None, IDS, chip)

    run.loads = 0
    return run


def test_result_names_chips_runs_and_scope(cmp):
    rows = mk(12) + [replace(r, chip="rtx4090", run="r9") for r in mk(12)]
    res = cmp(rows, chip="h100_sxm")
    out = res["text"]
    want = "chips h100_sxm; runs h100_sxm:r1; source runs rtx4090:r9; 48 pairs; G=12"
    assert res["scope"] == want
    assert "exchangeability under sign flip of family medians is assumed" in out
    assert "not a held-out result" in out and "chip scope h100_sxm" in out
    assert "minimum detectable effect: not computed" in out
    assert (
        out.splitlines()[-1] == f"VERDICT: IMPROVED ({want})"
    )  # a copy keeps its scope
    assert "not computable at G = 5" in show(tl.evaluate(mk(5), times(0.7), times(0.9)))


def test_chip_scope_keeps_the_rule_strict(cmp):
    rows = mk(8) + [replace(r, chip="b", run="r2") for r in mk(8)]
    cand = lambda r: None if r.chip == "b" else r.measured * 0.9
    out = cmp(rows, cand)["text"]
    assert "VERDICT: INCOMPARABLE" in out and "on chips b" in out
    assert "try chip scope h100_sxm" in out
    out = cmp(rows, cand, "h100_sxm")["text"]
    assert "VERDICT: IMPROVED" in out and "abstained: baseline 0, candidate 0" in out
    with pytest.raises(tl.TryError, match="no settled rows on chip 'zz'"):
        cmp(rows, cand, "zz")


def test_a_held_out_id_is_refused_before_any_record_is_read(cmp):
    with pytest.raises(tl.TryError, match="held out"):
        tl.compare(
            None, "a", "b", object(), [min(truth()[1])]
        )  # `led` unusable: never touched
    assert cmp.loads == 0


def test_unknown_predictor():
    with pytest.raises(tl.TryError, match="unknown predictor"):
        tl.predict_fn("nope", Path("."), [])
