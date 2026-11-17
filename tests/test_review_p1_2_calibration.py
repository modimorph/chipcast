"""Regression tests for review P1-2: calibration cannot leak into a later freeze's test set.

Each test fails on 25dfb8a (E4: `held_out` was self-declared, no `calibrated_from`).
"""

from __future__ import annotations

import datetime as dt

import pytest
from conftest import make_pred
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast import freeze as freeze_mod
from chipcast.freeze import FreezeError
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")

X = "gemm_bf16.4096x4096x4096"  # the calibration point
Y = "gemm_bf16.8192x8192x8192"  # a held-out workload
Z = "gemm_bf16.2048x2048x2048"
W = "gemm_bf16.1024x1024x1024"  # freeze A's own prediction in the setups below


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def names(res):
    return {c.name: c.ok for c in res.checks}


def detail(res, name):
    return next(c.detail for c in res.checks if c.name == name)


def calibrated(workload: str, cutoff: str = "2026-11-17T10:00:00Z", **over):
    return make_pred(
        workload_id=workload,
        transfer_mode="calibrated",
        held_out=True,
        point=1.1,
        low=1.0,
        high=1.2,
        inputs={"src_card": "a", "dst_card": "b", "history_cutoff_utc": cutoff},
        **over,
    )


def world_after_run1() -> tuple[World, object]:
    """Freeze A names X as a calibration point; run-001 measures X and Y."""
    w = World()
    fa = w.freeze(T0, w.preds(workloads=(Y,)), calibration=(X,))
    w.measure(fa, provider_start=T0 + s(120), end=T0 + s(600), values={X: 1.1, Y: 8.0})
    return w, fa


def test_e4_a_calibrated_prediction_for_the_calibration_point_is_refused():
    w, _ = world_after_run1()
    t1 = T0 + dt.timedelta(days=31)
    with pytest.raises(FreezeError, match="calibrated_from"):
        w.freeze(t1, [calibrated(X)])  # no calibrated_from at all
    with pytest.raises(FreezeError, match="calibrates this freeze"):
        w.freeze(t1, [calibrated(X)], calibrated_from=[("run-001", X)])
    with pytest.raises(FreezeError, match="earlier calibration point"):
        # calibrated from another workload, but X was freeze A's calibration point
        w.freeze(t1, [calibrated(X)], calibrated_from=[("run-001", Y)])


def test_freeze_refuses_unknown_or_unneeded_calibrated_from():
    w, _ = world_after_run1()
    t1 = T0 + dt.timedelta(days=31)
    with pytest.raises(FreezeError, match="not in the ledger"):
        w.freeze(t1, [calibrated(Z)], calibrated_from=[("run-404", X)])
    with pytest.raises(FreezeError, match="must be empty"):
        w.freeze(t1, w.preds(workloads=(Z,)), calibrated_from=[("run-001", X)])


def test_settle_computes_held_out_itself(monkeypatch):
    """Even if a freeze got through, settle does not trust the declared held_out."""
    w, _ = world_after_run1()
    t1 = T0 + dt.timedelta(days=31)
    with monkeypatch.context() as m:  # bypass the freeze-side refusal
        m.setattr(freeze_mod, "earlier_calibration_points", lambda *a: set())
        m.setattr(freeze_mod, "calibrated_from_problems", lambda *a: [])
        m.setattr(freeze_mod, "measured_before", lambda *a: set())
        frB = w.freeze(t1, [calibrated(X)], calibrated_from=[("run-001", Y)])
    w.measure(frB, provider_start=t1 + s(120), end=t1 + s(600), run_id="run-002")
    (res,) = settle_run(w.led, frB.freeze_id, "run-002", publish=False)
    assert res.held_out is False
    assert names(res)["workload_env"] is False and not res.ok
    assert "held_out=true" in detail(res, "workload_env")


def test_history_cutoff_after_the_freeze_is_refused_by_settle():
    w = World()
    # Y is a calibration point of A (review N2: calibrated_from names only those)
    fa = w.freeze(T0, w.preds(workloads=(W,)), calibration=(Y,))
    w.measure(fa, provider_start=T0 + s(120), end=T0 + s(600), values={Y: 8.0})
    t1 = T0 + dt.timedelta(hours=3)
    frB = w.freeze(
        t1,
        [calibrated(Z, cutoff="2026-12-20T00:00:00Z")],
        calibrated_from=[("run-001", Y)],
    )
    w.measure(
        frB,
        provider_start=t1 + s(120),
        end=t1 + s(600),
        run_id="run-002",
        values={Z: 1.1},
    )
    (res,) = settle_run(w.led, frB.freeze_id, "run-002", publish=False)
    assert names(res)["workload_env"] is False
    assert "history_cutoff_utc" in detail(res, "workload_env")


def test_a_calibration_run_that_ended_after_the_freeze_is_refused():
    w = World()
    # Y is a calibration point of A (review N2: calibrated_from names only those)
    fa = w.freeze(T0, w.preds(workloads=(W,)), calibration=(Y,))
    w.measure(fa, provider_start=T0 + s(120), end=T0 + s(600), values={Y: 8.0})
    t1 = T0 + s(300)  # frozen BEFORE run-001 ended (T0 + 600)
    frB = w.freeze(t1, [calibrated(Z)], calibrated_from=[("run-001", Y)])
    w.measure(
        frB,
        provider_start=t1 + s(120),
        end=t1 + s(900),
        run_id="run-002",
        values={Z: 1.1},
    )
    (res,) = settle_run(w.led, frB.freeze_id, "run-002", publish=False)
    assert names(res)["workload_env"] is False
    assert "ended after the freeze" in detail(res, "workload_env")


def test_honest_calibrated_freeze_settles_as_held_out():
    w, _ = world_after_run1()
    t1 = T0 + dt.timedelta(days=31)
    frB = w.freeze(t1, [calibrated(Z)], calibrated_from=[("run-001", X)])
    w.measure(
        frB,
        provider_start=t1 + s(120),
        end=t1 + s(600),
        run_id="run-002",
        values={Z: 1.1},
    )
    (res,) = settle_run(w.led, frB.freeze_id, "run-002", publish=False)
    assert res.ok and res.held_out is True
    assert res.abs_pct_error == pytest.approx(0.0)


def test_manifest_records_calibrated_from():
    from chipcast.schema import Manifest

    w, _ = world_after_run1()
    t1 = T0 + dt.timedelta(days=31)
    frB = w.freeze(t1, [calibrated(Z)], calibrated_from=[("run-001", X)])
    m = Manifest.model_validate_json(frB.manifest.read_text())
    assert [(c.run_id, c.workload_id) for c in m.calibrated_from] == [("run-001", X)]
    zero = w.freeze(t1 + s(5), w.preds(workloads=(Y,)))
    assert Manifest.model_validate_json(zero.manifest.read_text()).calibrated_from == []
