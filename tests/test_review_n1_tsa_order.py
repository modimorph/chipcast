"""Regression tests for review N1: manifests are ordered by TSA time, never by name.

Each test fails on 56129f5 (the order came from the author-chosen freeze_id time).
"""

from __future__ import annotations

import datetime as dt

import pytest
from conftest import make_pred
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast import freeze as freeze_mod
from chipcast.calibration import FREEZE_ID_SKEW_S
from chipcast.freeze import FreezeError, freeze
from chipcast.schema import CalibratedFrom
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")

X = "gemm_bf16.4096x4096x4096"  # freeze A's calibration point
V = "gemm_bf16.8192x8192x8192"
W = "gemm_bf16.1024x1024x1024"
DAY = dt.timedelta(days=1)


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def calibrated_x():
    return make_pred(
        workload_id=X,
        transfer_mode="calibrated",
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


def world_after_run1() -> World:
    """Freeze A (TSA time T0) names X and V as calibration points; run-001 measures both."""
    w = World()
    fa = w.freeze(T0, w.preds(workloads=(W,)), calibration=(X, V))
    w.measure(fa, provider_start=T0 + s(120), end=T0 + s(600), values={X: 1.1, V: 8.0})
    return w


def freeze_b(w: World, name_time: dt.datetime, tsa_time: dt.datetime):
    """The review's B1: the TSA clock says `tsa_time`, the author names it `name_time`."""
    w.tsa.set_time(tsa_time)
    return freeze(
        w.led,
        w.net,
        [calibrated_x()],
        "v0",
        "h100_sxm",
        [],
        now=name_time,
        calibrated_from=[CalibratedFrom(run_id="run-001", workload_id=V)],
    )


def test_b1_a_freeze_id_time_far_from_the_tsa_time_is_refused():
    w = world_after_run1()
    head = w.led.head()
    with pytest.raises(FreezeError, match="freeze_id time"):
        freeze_b(w, name_time=T0 - DAY, tsa_time=T0 + DAY)
    assert w.led.head() == head
    assert len(list(w.led.path("ledger", "manifests").glob("*.json"))) == 1


def test_the_skew_limit_is_300_seconds():
    assert FREEZE_ID_SKEW_S == 300
    w = world_after_run1()
    t = T0 + DAY
    with pytest.raises(FreezeError, match="freeze_id time"):
        freeze_b(w, name_time=t, tsa_time=t + s(301))
    # 299 s apart passes this check (the freeze then fails the calibration rule instead)
    with pytest.raises(FreezeError, match="earlier calibration point"):
        freeze_b(w, name_time=t, tsa_time=t + s(299))


def test_b1_ordering_ignores_the_name_even_if_the_name_check_is_bypassed(monkeypatch):
    """With the name check off, A is still earlier than B because the TSA says so."""
    w = world_after_run1()
    monkeypatch.setattr(freeze_mod, "freeze_id_time_problem", lambda *a: None)
    with pytest.raises(FreezeError, match="earlier calibration point"):
        freeze_b(w, name_time=T0 - DAY, tsa_time=T0 + DAY)


def test_b1_settle_fails_manifest_tsa_and_never_reports_held_out(monkeypatch):
    """Both freeze-side refusals bypassed: settle still refuses the record."""
    w = world_after_run1()
    monkeypatch.setattr(freeze_mod, "freeze_id_time_problem", lambda *a: None)
    monkeypatch.setattr(freeze_mod, "earlier_calibration_points", lambda *a: set())
    monkeypatch.setattr(freeze_mod, "calibrated_from_problems", lambda *a: [])
    monkeypatch.setattr(freeze_mod, "measured_before", lambda *a: set())
    t_b = T0 + DAY
    frb = freeze_b(w, name_time=T0 - DAY, tsa_time=t_b)
    w.measure(
        frb,
        provider_start=t_b + s(120),
        end=t_b + s(600),
        run_id="run-002",
        values={X: 1.1},
    )
    (res,) = settle_run(w.led, frb.freeze_id, "run-002", publish=False)
    names = {c.name: c for c in res.checks}
    assert names["manifest_tsa"].ok is False
    assert "freeze_id time" in names["manifest_tsa"].detail
    assert res.held_out is False  # A is earlier by TSA time, so X is not held out
    assert not res.ok
