"""Review S9 P0-1: one prediction settled against two runs counts once."""

from __future__ import annotations

import datetime as dt

from ledger_support import T0, World
from test_score import cell_of, rec

from chipcast.score import REPEAT_REASON, load_records, score, split_eligible
from chipcast.settle import settle_run


def test_two_runs_on_one_freeze_give_n_equal_to_the_number_of_predictions():
    w = World()
    fr = w.freeze(T0)
    for i, run in enumerate(["run-001", "run-002"]):
        w.measure(
            fr,
            provider_start=T0 + dt.timedelta(seconds=120 + 600 * i),
            end=T0 + dt.timedelta(seconds=600 + 600 * i),
            run_id=run,
            job_id=f"ap-{i}",
        )
        settle_run(w.led, fr.freeze_id, run, publish=False, net=w.net)
    recs = load_records(w.led)
    n_pred = len({r.pred_id for r in recs})
    assert len(recs) == 2 * n_pred  # the loader keeps every settlement line
    keep, dropped = split_eligible(recs)
    assert len(keep) == n_pred
    assert dropped == {REPEAT_REASON: n_pred}


def test_twenty_predictions_settled_twice_stay_below_the_n_30_bar():
    first = [rec(i, family=f"fam{i % 6}") for i in range(20)]
    again = [rec(i, family=f"fam{i % 6}") for i in range(20)]  # same pred_ids
    cells, dropped = score(first + again)
    c = cell_of(cells)
    assert c.n == 20 and not c.sufficient
    assert dropped == {REPEAT_REASON: 20}


def test_the_first_valid_settlement_wins_and_an_invalid_one_does_not_hide_it():
    bad = rec(0, ok=False)
    good = rec(0, abs_err=5.0)
    later = rec(0, abs_err=50.0)
    keep, dropped = split_eligible([bad, good, later])
    assert keep == [good]
    assert dropped == {"settlement not valid": 1, REPEAT_REASON: 1}


def test_rank_pairs_never_pair_a_prediction_with_itself():
    from chipcast.score import rank_pairs

    rows = [rec(0, measured=10.0, point=10.0), rec(0, measured=10.0, point=10.0)]
    keep, _ = split_eligible(rows)
    assert rank_pairs(keep) == (0, 0, 0)
