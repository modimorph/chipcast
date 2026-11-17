"""Scoring and report (v3 S9): synthetic records with known answers."""

from __future__ import annotations

import datetime as dt
import statistics

import pytest
from ledger_support import T0, World

from chipcast.report import EFF_TRANSFER_HEADER, render_report
from chipcast.score import (
    BOOTSTRAP_SEED,
    ONE_CHIP_SENTENCE,
    Rec,
    bar_status,
    cluster_bootstrap_ci,
    headline_cells,
    load_records,
    quantile,
    rank_pairs,
    score,
    split_eligible,
    wilson,
)


def rec(i: int, abs_err: float = 10.0, family: str | None = None, **over) -> Rec:
    d = {
        "pred_id": f"{i:064x}",
        "chip": "h100_sxm",
        "chip_tier": "T1",
        "klass": "transferable",
        "instr_match": "differs",
        "slice": "out",
        "kind": "gemm",
        "predictor": "spec_roofline",
        "predictor_tier": "baseline",
        "transfer_mode": "zero_shot",
        "held_out": True,
        "family": family or f"fam{i % 6}",
        "workload_id": f"w{i}",
        "point": 10.0 + i,
        "measured": 10.0 + i,
        "signed_pct_error": abs_err,
        "abs_pct_error": abs_err,
        "in_interval": True,
    }
    d.update(over)
    return Rec(**d)


def cell_of(
    cells, kind="all", predictor="spec_roofline", im="differs", mode="zero_shot"
):
    return next(
        c
        for c in cells
        if c.key[4] == kind
        and c.key[5] == predictor
        and c.key[2] == im
        and c.key[6] == mode
    )


# ------------------------------------------------------------------ statistics by hand


def test_wilson_known_values():
    p, lo, hi = wilson(8, 10)
    assert (
        p == 0.8
        and lo == pytest.approx(0.4902, abs=1e-3)
        and hi == pytest.approx(0.9433, abs=1e-3)
    )
    p, lo, hi = wilson(0, 10)
    assert p == 0.0 and lo == 0.0 and hi == pytest.approx(0.2775, abs=1e-3)
    assert wilson(0, 0) is None


def test_quantile_linear_rule():
    assert quantile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5


def test_cluster_bootstrap_is_deterministic_and_degenerate_for_equal_values():
    cl = {("c", f"f{i}"): [10.0, 10.0] for i in range(6)}
    assert cluster_bootstrap_ci(cl, statistics.median) == (10.0, 10.0)
    cl = {("c", f"f{i}"): [float(i)] for i in range(8)}
    a = cluster_bootstrap_ci(cl, statistics.median)
    assert a == cluster_bootstrap_ci(cl, statistics.median)  # same seed, same answer
    few = cluster_bootstrap_ci(cl, statistics.median, resamples=30)
    assert few != cluster_bootstrap_ci(
        cl, statistics.median, resamples=30, seed=BOOTSTRAP_SEED + 1
    )
    assert 0.0 <= a[0] <= a[1] <= 7.0


def test_rank_pairs_by_hand_with_a_close_call():
    rows = [
        rec(0, measured=10.0, point=11.0),
        rec(1, measured=20.0, point=60.0),
        rec(2, measured=40.0, point=50.0),
        rec(3, measured=41.0, point=45.0),
    ]
    # pairs AB ok, AC ok, AD ok, BC wrong, BD wrong, CD close (2.5% gap)
    assert rank_pairs(rows) == (3, 5, 1)


def test_rank_pairs_stay_inside_one_chip_and_kind():
    rows = [
        rec(0, measured=10.0, point=10.0),
        rec(1, measured=20.0, point=20.0, chip="h200"),
        rec(2, measured=30.0, point=30.0, kind="copy"),
    ]
    assert rank_pairs(rows) == (0, 0, 0)


def test_equal_predictions_count_as_wrong():
    rows = [rec(0, measured=10.0, point=5.0), rec(1, measured=20.0, point=5.0)]
    assert rank_pairs(rows) == (0, 1, 0)


# ------------------------------------------------------------------ cells


def forty_records():
    # abs errors 1..40, signed = +abs, 30 of 40 inside the interval, 8 families
    out = []
    for i in range(40):
        out.append(
            rec(
                i,
                abs_err=float(i + 1),
                family=f"fam{i % 8}",
                in_interval=i < 30,
                point=100.0 + i,
                measured=100.0 + i,
            )
        )
    return out


def test_sufficient_cell_metrics_by_hand():
    cells, dropped = score(forty_records())
    c = cell_of(cells)
    assert (
        c.sufficient
        and c.n == 40
        and c.n_families == 8
        and c.n_chips == 1
        and dropped == {}
    )
    m = c.metrics
    assert m["mdape_pct"] == 20.5  # median of 1..40
    assert m["p90_abs_pct"] == pytest.approx(36.1)  # pos 0.9 * 39 = 35.1 -> 36 + 0.1
    assert m["signed_bias_pct"] == 20.5
    cov = m["coverage"]
    w = wilson(30, 40)
    assert cov["point"] == 0.75 and cov["ci95"] == [w[1], w[2]] and cov["n"] == 40
    lo, hi = m["mdape_ci95_pct"]
    assert lo <= 20.5 <= hi
    assert "seed 20261117" in m["mdape_ci_basis"]


def test_n12_cell_is_insufficient_and_prints_no_number():
    rows = [rec(i, abs_err=12.0 + i, family=f"fam{i % 3}") for i in range(12)]
    cells, _ = score(rows)
    c = cell_of(cells)
    assert (
        not c.sufficient and c.label == "INSUFFICIENT (n=12, families=3), do not trust"
    )
    d = c.as_dict()
    assert "metrics" not in d and d["status"] == "INSUFFICIENT"
    md, js = render_report(cells, {}, title="t")
    row = next(
        x
        for x in md.splitlines()
        if "INSUFFICIENT (n=12, families=3), do not trust" in x
    )
    assert "%" not in row  # never a bare percentage
    assert js["headline_cells"] == []


def test_boundaries_n_30_and_5_families_pass_29_or_4_fail():
    ok = [rec(i, family=f"fam{i % 5}") for i in range(30)]
    assert cell_of(score(ok)[0]).sufficient
    assert not cell_of(score(ok[:29])[0]).sufficient
    four = [rec(i, family=f"fam{i % 4}") for i in range(40)]
    c = cell_of(score(four)[0])
    assert not c.sufficient and "families=4" in c.label


def test_supply_limited_chip_may_use_n_20_and_is_labelled():
    rows = [
        rec(i, chip="b300", chip_tier="T2", family=f"fam{i % 5}") for i in range(20)
    ]
    assert not cell_of(score(rows)[0]).sufficient
    c = cell_of(score(rows, supply_limited=["b300"])[0])
    assert c.sufficient and c.supply_limited and c.as_dict()["supply_limited"] is True


def test_calibrated_cell_carries_k_and_the_calibration_line():
    rows = [
        rec(
            i,
            family=f"fam{i % 6}",
            transfer_mode="calibrated",
            calib_k=4,
            predictor="wave_scaling",
        )
        for i in range(30)
    ]
    c = cell_of(score(rows)[0], predictor="wave_scaling", mode="calibrated")
    assert c.metrics["k"] == 4
    assert (
        c.metrics["calibration_line"]
        == "calibration points chosen in the manifest, excluded from the test set"
    )


def test_per_kind_and_all_cells_exist():
    rows = [rec(i, family=f"fam{i % 6}", kind="gemm") for i in range(20)] + [
        rec(100 + i, family=f"c{i % 6}", kind="copy") for i in range(20)
    ]
    cells, _ = score(rows)
    assert cell_of(cells, kind="all").n == 40
    assert cell_of(cells, kind="gemm").n == 20 and cell_of(cells, kind="copy").n == 20


# ------------------------------------------------------------------ eligibility and headline


def test_ineligible_records_are_counted_not_scored():
    rows = [
        rec(0),
        rec(1, ok=False),
        rec(2, precondition_violated=True, predictor="eff_transfer"),
        rec(3, order_witness="self"),  # rented chip, order not proven
        rec(
            4, chip="rtx4090", chip_tier="T0", order_witness="self"
        ),  # own machine: kept
        rec(5, transfer_mode="calibrated", held_out=False),
    ]
    keep, dropped = split_eligible(rows)
    assert [r.pred_id for r in keep] == [rows[0].pred_id, rows[4].pred_id]
    assert sum(dropped.values()) == 4 and len(dropped) == 4


def test_headline_never_has_insufficient_eff_transfer_or_t0():
    big = [rec(i, family=f"fam{i % 6}") for i in range(40)]
    eff = [
        rec(
            100 + i,
            family=f"fam{i % 6}",
            predictor="eff_transfer",
            slice="in",
            instr_match="same",
        )
        for i in range(40)
    ]
    t0 = [
        rec(
            200 + i,
            family=f"fam{i % 6}",
            chip="rtx4090",
            chip_tier="T0",
            order_witness="self",
        )
        for i in range(40)
    ]
    small = [
        rec(300 + i, family=f"fam{i % 2}", predictor="wave_scaling") for i in range(12)
    ]
    cells, _ = score(big + eff + t0 + small)
    head = headline_cells(cells)
    assert head and all(c.sufficient for c in head)
    assert {c.key[5] for c in head} == {"spec_roofline"} and {
        c.key[0] for c in head
    } == {"T1"}


def test_bar_status_pass_fragile_fail():
    assert bar_status(15.0, 12.0, 18.0, 20.0, at_most=True) == "pass"
    assert bar_status(18.0, 15.0, 24.0, 20.0, at_most=True) == "pass (fragile)"
    assert bar_status(22.0, 19.0, 25.0, 20.0, at_most=True) == "fail"
    assert bar_status(0.85, 0.82, 0.9, 0.80, at_most=False) == "pass"
    assert bar_status(0.82, 0.7, 0.9, 0.80, at_most=False) == "pass (fragile)"


# ------------------------------------------------------------------ report


def test_report_template_rules():
    rows = (
        [rec(i, family=f"fam{i % 6}", instr_match="same") for i in range(40)]
        + [rec(100 + i, family=f"fam{i % 6}", instr_match="differs") for i in range(40)]
        + [
            rec(
                200 + i,
                family=f"fam{i % 6}",
                predictor="eff_transfer",
                slice="in",
                instr_match="same",
            )
            for i in range(40)
        ]
    )
    cells, dropped = score(rows)
    abst = [{"predictor": "eff_transfer", "reasons": ["same_instruction_class: x"]}] * 3
    md, js = render_report(cells, dropped, title="v0.1", abstentions=abst)
    t1 = md.split("## T1 Hopper")[1].split("## Rough prior")[0]
    assert "n_chips = 1" in t1 and ONE_CHIP_SENTENCE in t1
    assert "| same |" in t1 and "| differs |" in t1  # both rows shown
    assert "eff_transfer" not in t1  # never in a tier table
    rough = md.split("## Rough prior: eff_transfer")[1]
    assert EFF_TRANSFER_HEADER in rough and "Abstentions: 3" in rough
    assert "close calls (measured gap under 10%)" in t1
    assert "bar <= 20%" in t1 and "pass" in t1
    assert js["n_chips_per_tier"]["T1"] == 1 and js["bootstrap"]["seed"] == 20261117


# ------------------------------------------------------------------ loader on a real ledger


def test_load_records_joins_settlements_with_predictions_and_measurements():
    from chipcast.settle import settle_run

    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    (r,) = load_records(w.led)
    assert (r.chip, r.chip_tier, r.predictor, r.kind, r.transfer_mode) == (
        "h100_sxm",
        "T1",
        "spec_roofline",
        "gemm",
        "zero_shot",
    )
    assert (
        r.measured == 1.1 and r.point == 1.0 and r.ok and r.order_witness == "provider"
    )
    assert r.signed_pct_error == pytest.approx((1.0 - 1.1) / 1.1 * 100)
    assert r.family == "gemm_bf16.square"
    cells, dropped = score([r])
    assert cell_of(cells).n == 1 and not cell_of(cells).sufficient and dropped == {}
