"""Review 20 Nov 2026, P0-1: a reused run id must not hide open runs from the spend caps."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from ledger_support import World
from test_spend import BUDGET, H100, NOW, ROUTES, _launch_args, _modal_app_module, req

from chipcast.spend import (
    SpendRefused,
    authorize,
    check,
    committed,
    record_spend,
    summarize,
)

ROOT = Path(__file__).resolve().parents[1]
Q = "settle freeze v0.h100_sxm on H100: the 4090 has no wgmma"


def _gate():
    return SimpleNamespace(
        freeze_id="v0.h100_sxm.20261120T110000",
        app_name="chipcast-0123456789abcdef",
        freeze_sha="a" * 40,
    )


def _total(w) -> float:
    return sum(u for _, u, _ in committed(w.led))


def test_the_review_scenario_is_refused_at_booking():
    """Book rA, close it at $0.10, then try six more launches with the same id."""
    w = World()
    authorize(w.led, req(run_id="rA"), H100, BUDGET, NOW)
    record_spend(w.led, "rA", 0.10, NOW, "bill")
    for i in range(6):
        with pytest.raises(SpendRefused, match="already in the ledger"):
            authorize(
                w.led, req(run_id="rA"), H100, BUDGET, NOW + dt.timedelta(minutes=i + 1)
            )
    runs = w.led.path("ledger", "runs.jsonl").read_text().splitlines()
    assert len(runs) == 1  # nothing was appended by a refused booking
    assert _total(w) == pytest.approx(0.10)


def test_a_reused_id_is_refused_while_the_first_run_is_still_open():
    w = World()
    authorize(w.led, req(run_id="rA"), H100, BUDGET, NOW)
    with pytest.raises(SpendRefused, match="already in the ledger"):
        authorize(w.led, req(run_id="rA"), H100, BUDGET, NOW)
    with pytest.raises(SpendRefused, match="already in the ledger"):
        check(w.led, req(run_id="rA"), H100, BUDGET, NOW)  # the dry check says it too


def test_the_own_machine_cannot_reuse_an_id_either():
    w = World()
    pc = ROUTES["rtx4090"]
    authorize(w.led, req(chip="rtx4090", question=None, run_id="rP"), pc, BUDGET, NOW)
    with pytest.raises(SpendRefused, match="already in the ledger"):
        check(w.led, req(chip="rtx4090", question=None, run_id="rP"), pc, BUDGET, NOW)


def _append_run(w, run_id: str, est: float, when: dt.datetime) -> None:
    """Write a run entry the way an old ledger or a hand edit could: no uniqueness check."""
    w.led.append(
        "runs.jsonl",
        {
            "run_id": run_id,
            "freeze_id": "f",
            "chip": "h100_sxm",
            "provider": "modal",
            "question": Q,
            "start_utc": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timeout_s": 1200,
            "est_usd": est,
            "max_end_utc": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )


def test_the_cap_sums_count_duplicate_ids_even_when_the_ledger_already_has_them():
    """Robust on its own: the P0 repro, written straight into the files (no booking check)."""
    w = World()
    _append_run(w, "rA", 1.71, NOW)
    record_spend(w.led, "rA", 0.10, NOW, "bill")
    for i in range(6):
        _append_run(w, "rA", 1.71, NOW + dt.timedelta(minutes=i + 1))
    assert _total(w) == pytest.approx(0.10 + 6 * 1.71)  # was 0.10
    s = summarize(w.led, BUDGET, NOW + dt.timedelta(hours=1))
    assert s["month_usd"] == pytest.approx(0.10 + 6 * 1.71, abs=1e-5)
    assert len(s["open_runs"]) == 6
    # and the v0.1 cap sees it: a new launch is refused although only $0.10 was ever billed
    with pytest.raises(SpendRefused, match="v0.1 cap"):
        check(w.led, req(run_id="fresh"), H100, BUDGET, NOW + dt.timedelta(hours=1))


def test_two_runs_with_two_spend_rows_pair_one_to_one():
    w = World()
    _append_run(w, "rA", 1.71, NOW)
    _append_run(w, "rA", 1.71, NOW + dt.timedelta(minutes=1))
    record_spend(w.led, "rA", 0.50, NOW, "first bill")
    record_spend(w.led, "rA", 0.40, NOW, "second bill")
    assert _total(w) == pytest.approx(0.90)
    # a third spend row has no run left to close; it still counts as money
    record_spend(w.led, "rA", 0.25, NOW, "extra")
    assert _total(w) == pytest.approx(1.15)


def test_a_plain_billed_run_still_counts_once():
    w = World()
    authorize(w.led, req(run_id="r1"), H100, BUDGET, NOW)
    authorize(w.led, req(run_id="r2"), H100, BUDGET, NOW)
    record_spend(w.led, "r1", 1.0, NOW, "bill")
    assert _total(w) == pytest.approx(1.0 + 1200 / 3600 * 3.95 * 1.3)


def test_launch_with_run_id_reused_is_refused_by_the_cli_path(capsys):
    """`modal_app.py --launch --run-id rA` (what `make bench-modal RUN_ID=rA` runs)."""
    w = World()
    authorize(w.led, req(run_id="rA"), H100, BUDGET, NOW)
    record_spend(w.led, "rA", 0.10, NOW, "bill")
    mod = _modal_app_module()
    for yes in (False, True):
        rc = mod.launch(
            _launch_args(w, question=Q, run_id="rA", yes_spend=yes),
            H100,
            ROUTES,
            _gate(),
        )
        assert rc == 3
        assert "already in the ledger" in capsys.readouterr().err
    runs = w.led.path("ledger", "runs.jsonl").read_text().splitlines()
    assert [json.loads(x)["run_id"] for x in runs] == ["rA"]


def test_make_bench_modal_passes_run_id_to_the_launch_flag():
    out = subprocess.run(
        [
            "make",
            "-n",
            "bench-modal",
            "CHIP=h100_sxm",
            "FREEZE_ID=f1",
            f"QUESTION={Q}",
            "RUN_ID=rA",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "--run-id rA" in out
