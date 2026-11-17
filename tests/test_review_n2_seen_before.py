"""Regression tests for review N2: a workload measured before the freeze is never held out.

Each test fails on 56129f5 (`held_out` looked only at declared calibration points).
"""

from __future__ import annotations

import datetime as dt

import pytest
from conftest import make_pred
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast import freeze as freeze_mod
from chipcast.calibration import measured_before
from chipcast.freeze import FreezeError
from chipcast.settle import settle_run
from chipcast.witness import TSA_CHAIN_DIR

pytestmark = pytest.mark.usefixtures("no_socket")

X = "gemm_bf16.4096x4096x4096"  # measured in run-001 as a plain validation workload
V = "gemm_bf16.8192x8192x8192"  # run-001's other workload; never a calibration point here
W = "gemm_bf16.1024x1024x1024"  # freeze A's own prediction
Z = "gemm_bf16.2048x2048x2048"  # never measured before freeze B
T1 = T0 + dt.timedelta(days=1)


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def pred(workload: str, mode: str):
    return make_pred(
        workload_id=workload,
        transfer_mode=mode,
        held_out=True,
        point=1.1,
        low=1.0,
        high=1.2,
        inputs={
            "src_card": "a",
            "dst_card": "b",
            "history_cutoff_utc": "2026-11-17T12:30:00Z",
        },
    )


def world(calibration=()) -> World:
    """Freeze A; run-001 (stamped T0+600) measures X, V and W on h100_sxm."""
    w = World()
    fa = w.freeze(T0, w.preds(workloads=(W,)), calibration=calibration)
    w.measure(
        fa,
        provider_start=T0 + s(120),
        end=T0 + s(600),
        values={X: 1.1, V: 8.0, W: 0.5},
    )
    return w


def settle_b(w: World, fr):
    w.measure(
        fr,
        provider_start=T1 + s(120),
        end=T1 + s(600),
        run_id="run-002",
        values={X: 1.1, Z: 1.1},
    )
    return settle_run(w.led, fr.freeze_id, "run-002", publish=False)


def test_b2_calibrated_from_must_name_an_earlier_calibration_point():
    w = world(calibration=())  # nothing was ever a calibration point
    head = w.led.head()
    with pytest.raises(FreezeError, match="no earlier manifest"):
        w.freeze(T1, [pred(X, "calibrated")], calibrated_from=[("run-001", V)])
    assert w.led.head() == head


def test_b2_a_calibrated_prediction_for_an_already_measured_workload_is_refused():
    w = world(calibration=(V,))  # V is a calibration point, X is not
    with pytest.raises(FreezeError, match="measured before this freeze"):
        w.freeze(T1, [pred(X, "calibrated")], calibrated_from=[("run-001", V)])


def test_b2_settle_marks_it_not_held_out_when_the_freeze_guards_are_bypassed(
    monkeypatch,
):
    w = world(calibration=(V,))
    monkeypatch.setattr(freeze_mod, "measured_before", lambda *a: set())
    frb = w.freeze(T1, [pred(X, "calibrated")], calibrated_from=[("run-001", V)])
    (res,) = settle_b(w, frb)
    assert res.held_out is False
    detail = next(c.detail for c in res.checks if c.name == "workload_env")
    assert "measured before the freeze" in detail
    assert not res.ok


def test_b3_zero_shot_for_a_measured_workload_is_not_held_out_but_stays_valid():
    w = world()
    frb = w.freeze(T1, [pred(X, "zero_shot"), pred(Z, "zero_shot")])
    settled = settle_b(w, frb)
    assert len(settled) == 2
    seen = next(r for r in settled if r.measurement.workload_id == X)
    fresh = next(r for r in settled if r.measurement.workload_id == Z)
    assert seen.held_out is False and seen.ok  # labeled, not dropped
    assert fresh.held_out is True and fresh.ok  # control: never measured before


def test_a_measurement_stamped_after_the_freeze_does_not_count():
    w = world()
    chain = w.led.path(*TSA_CHAIN_DIR.split("/"))
    assert measured_before(w.led, "h100_sxm", T0 + s(300), chain) == set()
    assert measured_before(w.led, "h100_sxm", T0 + s(600), chain) == {X, V, W}
    assert measured_before(w.led, "b200", T1, chain) == set()  # other chip
