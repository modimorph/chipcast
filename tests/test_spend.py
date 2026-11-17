"""Spend caps and the 4090-first rule (v3 S9)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from ledger_support import World

from chipcast.ledger import verify_chain
from chipcast.runner_gate import ChipRoute, load_routes
from chipcast.spend import (
    Budget,
    RunRequest,
    SpendRefused,
    authorize,
    check,
    estimate_usd,
    load_budget,
    record_spend,
)

ROOT = Path(__file__).resolve().parents[1]
ROUTES = load_routes(ROOT / "config" / "chips.yaml")
H100, B200, PC = ROUTES["h100_sxm"], ROUTES["b200"], ROUTES["rtx4090"]
BUDGET = load_budget(ROOT / "config" / "budget.yaml")
NOW = dt.datetime(2026, 11, 20, 12, 0, 0, tzinfo=dt.UTC)
Q = "settle freeze v0.h100_sxm on H100: the 4090 has no wgmma"


def req(chip="h100_sxm", question=Q, timeout_s=1200.0, run_id="r1"):
    return RunRequest(run_id, "v0.h100_sxm.20261120T110000", chip, question, timeout_s)


def test_estimate_by_hand():
    # 1200 s = 1/3 h x $3.95 x 1.3
    assert estimate_usd(1200, 3.95, 1.3) == pytest.approx(1.7116666667)
    assert BUDGET.safety_factor == 1.3 and BUDGET.v0_1_cap_usd == 5.0


def test_a_rented_launch_without_a_question_is_refused():
    w = World()
    for q in (None, "", "   ", "need the chip"):
        with pytest.raises(SpendRefused, match="4090 first"):
            check(w.led, req(question=q), H100, BUDGET, NOW)
    assert not w.led.path("ledger", "runs.jsonl").exists()  # a refusal writes nothing


def test_the_own_machine_needs_no_question_and_costs_nothing():
    w = World()
    assert check(w.led, req(chip="rtx4090", question=None), PC, BUDGET, NOW) == 0.0


def test_a_good_question_passes_and_authorize_logs_the_run_before_launch():
    w = World()
    entry = authorize(w.led, req(), H100, BUDGET, NOW)
    assert entry["question"] == Q and entry["provider"] == "modal"
    assert entry["est_usd"] == pytest.approx(1.711667, abs=1e-6)
    assert entry["start_utc"] == "2026-11-20T12:00:00Z"
    assert (
        entry["max_end_utc"] == "2026-11-20T12:35:00Z"
    )  # timeout 1200 s + 15 min reaper margin
    assert verify_chain(w.led.path("ledger", "runs.jsonl")) == 1


def test_an_open_run_counts_at_its_estimate_until_spend_is_recorded():
    w = World()
    authorize(w.led, req(run_id="r1"), H100, BUDGET, NOW)
    authorize(w.led, req(run_id="r2"), H100, BUDGET, NOW)  # 2 x 1.71 = 3.42, under $5
    with pytest.raises(SpendRefused, match="v0.1 cap"):
        check(w.led, req(run_id="r3"), H100, BUDGET, NOW)  # 3.42 + 1.71 = 5.13 > 5
    record_spend(w.led, "r1", 1.0, NOW, "actual from the Modal bill")
    # r1 now counts 1.00 instead of 1.71, so a third run fits: 1.00 + 1.71 + 1.71 = 4.42
    assert check(w.led, req(run_id="r3"), H100, BUDGET, NOW) == pytest.approx(
        1.711667, abs=1e-6
    )


def test_record_spend_needs_a_logged_run_and_a_non_negative_amount():
    w = World()
    with pytest.raises(SpendRefused, match="no runs.jsonl entry"):
        record_spend(w.led, "ghost", 1.0, NOW, "x")
    authorize(w.led, req(), H100, BUDGET, NOW)
    with pytest.raises(SpendRefused, match="negative"):
        record_spend(w.led, "r1", -1.0, NOW, "x")


def test_per_run_cap():
    w = World()
    with pytest.raises(SpendRefused, match="per-run cap"):
        check(
            w.led, req(chip="b200", timeout_s=10 * 3600), B200, BUDGET, NOW
        )  # 10 h x 6.25 x 1.3 = $81


BIG = Budget(
    500.0, 15.0, 40.0, 80.0, 10_000.0, 1.3
)  # a budget with the v0.1 cap out of the way
RUNPOD = ChipRoute("b200", "runpod", "sm_100", 6.0)


def _spent(w, run_id, usd, when):
    w.led.append(
        "runs.jsonl",
        {
            "run_id": run_id,
            "freeze_id": "f",
            "chip": "b200",
            "provider": "runpod",
            "question": Q,
            "start_utc": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timeout_s": 1200,
            "est_usd": usd,
            "max_end_utc": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    record_spend(w.led, run_id, usd, when, "test")


def test_day_cap():
    w = World()
    _spent(w, "a", 39.0, NOW - dt.timedelta(hours=3))
    with pytest.raises(SpendRefused, match="day cap"):
        check(w.led, req(chip="b200"), RUNPOD, BIG, NOW)  # 39 + 2.6 > 40
    # the same money spent yesterday does not count against today
    w2 = World()
    _spent(w2, "a", 39.0, NOW - dt.timedelta(days=1))
    assert check(w2.led, req(chip="b200"), RUNPOD, BIG, NOW) > 0


def test_just_under_the_alert_line_passes():
    w = World()
    for i, day in enumerate(
        range(1, 12)
    ):  # 11 x $36 = $396; + $2.60 = $398.60, under $400
        _spent(w, f"m{i}", 36.0, dt.datetime(2026, 11, day, 9, 0, tzinfo=dt.UTC))
    assert check(w.led, req(chip="b200"), RUNPOD, BIG, NOW) == pytest.approx(2.6)


def test_alert_line_by_hand():
    w = World()
    for i, day in enumerate(range(1, 12)):
        _spent(
            w, f"m{i}", 36.4, dt.datetime(2026, 11, day, 9, 0, tzinfo=dt.UTC)
        )  # $400.40
    with pytest.raises(SpendRefused, match="80% of the month cap"):
        check(w.led, req(chip="b200"), RUNPOD, BIG, NOW)
    assert (
        check(w.led, req(chip="b200"), RUNPOD, BIG, NOW, owner_ok=True) > 0
    )  # the owner said yes
    over = World()
    for i, day in enumerate(range(1, 14)):
        _spent(
            over, f"o{i}", 38.4, dt.datetime(2026, 11, day, 9, 0, tzinfo=dt.UTC)
        )  # $499.20
    with pytest.raises(SpendRefused, match="month cap"):
        check(
            over.led, req(chip="b200"), RUNPOD, BIG, NOW, owner_ok=True
        )  # the owner's yes never lifts the cap


def _modal_app_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "modal_app_under_test", ROOT / "runners" / "modal_app.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _launch_args(w, **over):
    from types import SimpleNamespace

    d = {
        "repo": str(w.repo),
        "question": "",
        "run_id": "r9",
        "timeout_s": 1200.0,
        "yes_spend": False,
        "owner_ok": False,
    }
    d.update(over)
    return SimpleNamespace(**d)


def test_launch_is_refused_without_a_question_and_stops_before_spending_without_yes(
    capsys,
):
    from types import SimpleNamespace

    w = World()
    mod = _modal_app_module()
    gate = SimpleNamespace(
        freeze_id="v0.h100_sxm.20261120T110000",
        app_name="chipcast-0123456789abcdef",
        freeze_sha="a" * 40,
    )
    rc = mod.launch(_launch_args(w), H100, ROUTES, gate)
    assert rc == 3 and "4090 first" in capsys.readouterr().err
    rc = mod.launch(
        _launch_args(w, question=Q), H100, ROUTES, gate
    )  # checks pass, no --yes-spend
    out = capsys.readouterr().out
    assert rc == 0 and "not launched" in out and "estimate $1.71" in out
    assert not w.led.path(
        "ledger", "runs.jsonl"
    ).exists()  # nothing was logged, nothing spent
