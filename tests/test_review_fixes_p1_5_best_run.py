"""Review 20 Nov 2026, P1-5: which run of a prediction is scored must not depend on the order in
which `settle` was called. The rule: the earliest verified measurement stamp (`t_end_tsa`)."""

from __future__ import annotations

import datetime as dt

import pytest
from ledger_support import T0, World
from test_score import rec

from chipcast.score import REPEAT_REASON, load_records, split_eligible
from chipcast.settle import settle_run

W = "gemm_bf16.4096x4096x4096"


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def two_runs(settle_order: list[str]):
    """run-A is measured first and is worse; run-B is measured later and is better."""
    w = World()
    fr = w.freeze(T0)
    for run, start, end, value, job in (
        ("run-A", 120, 600, 1.50, "ap-a"),
        ("run-B", 700, 1200, 1.10, "ap-b"),
    ):
        w.measure(
            fr,
            provider_start=T0 + s(start),
            end=T0 + s(end),
            run_id=run,
            job_id=job,
            values={W: value},
        )
    for run in settle_order:
        settle_run(w.led, fr.freeze_id, run, publish=False, net=w.net)
    return w


@pytest.mark.parametrize("order", [["run-A", "run-B"], ["run-B", "run-A"]])
def test_the_earliest_stamped_run_is_scored_whatever_the_settle_order(order):
    w = two_runs(order)
    recs = load_records(w.led)
    assert [r.run_id for r in recs] == order  # ledger order is the settle order
    keep, dropped = split_eligible(recs)
    assert [r.run_id for r in keep] == [
        "run-A"
    ]  # the earlier stamp, not the better value
    assert dropped == {REPEAT_REASON: 1}  # the later run is reported as extra


def test_the_record_carries_the_verified_stamp_time():
    w = two_runs(["run-A", "run-B"])
    a, b = load_records(w.led)
    assert a.t_end_tsa < b.t_end_tsa and a.freeze_id and a.run_id == "run-A"


def test_unit_the_earlier_stamp_wins_even_when_it_comes_later_in_the_file():
    late = rec(0, abs_err=2.0, run_id="late", t_end_tsa="2026-11-20T12:00:00Z")
    early = rec(0, abs_err=40.0, run_id="early", t_end_tsa="2026-11-20T10:00:00Z")
    keep, dropped = split_eligible([late, early])
    assert keep == [early] and dropped == {REPEAT_REASON: 1}
    keep, _ = split_eligible([early, late])  # the other file order: same pick
    assert keep == [early]


def test_an_ineligible_earlier_run_does_not_hide_the_next_one_and_is_counted():
    bad = rec(0, ok=False, run_id="bad", t_end_tsa="2026-11-20T09:00:00Z")
    good = rec(0, run_id="good", t_end_tsa="2026-11-20T10:00:00Z")
    keep, dropped = split_eligible([good, bad])
    assert keep == [good] and dropped == {"settlement not valid": 1}


def test_records_without_a_stamp_keep_the_old_ledger_order_rule():
    first, second = rec(0, abs_err=1.0), rec(0, abs_err=9.0)
    keep, _ = split_eligible([first, second])
    assert keep == [first]
    keep, _ = split_eligible(
        [rec(0, run_id="x", t_end_tsa="2026-11-20T10:00:00Z"), first]
    )
    assert [r.run_id for r in keep] == [
        "x"
    ]  # a stamped record outranks an unstamped one
