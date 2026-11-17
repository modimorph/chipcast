"""Regression tests for review P1-4: more than one freeze per month per (suite, chip, predictor).

Each test fails on 25dfb8a (the prediction path had no freeze_id).
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.freeze import FreezeError, assert_frozen
from chipcast.schema import Manifest

pytestmark = pytest.mark.usefixtures("no_socket")

W1 = "gemm_bf16.4096x4096x4096"
W2 = "gemm_bf16.8192x8192x8192"


def test_two_freezes_same_chip_same_month_same_predictor():
    w = World()
    a = w.freeze(T0, w.preds(workloads=(W1,)))
    b = w.freeze(T0 + dt.timedelta(days=1), w.preds(workloads=(W2,)))
    assert a.freeze_id != b.freeze_id
    ma = Manifest.model_validate_json(a.manifest.read_text())
    mb = Manifest.model_validate_json(b.manifest.read_text())
    (fa,), (fb,) = ma.files, mb.files
    assert fa.path != fb.path
    assert fa.path.endswith(f"/{a.freeze_id}.spec_roofline.json")
    assert fb.path.endswith(f"/{b.freeze_id}.spec_roofline.json")
    assert fa.path.startswith("ledger/predictions/2026-11/")
    assert fb.path.startswith("ledger/predictions/2026-11/")
    for fr in (a, b):
        assert assert_frozen(w.led, fr.freeze_id) == fr.t_freeze_tsa
    # both prediction files stay on disk, each hashed by its own manifest
    assert len(list(w.led.path("ledger", "predictions", "2026-11").glob("*.json"))) == 2
    assert (
        json.loads(w.led.path(*fa.path.split("/")).read_text())[0]["workload_id"] == W1
    )


def test_zero_shot_and_calibrated_frozen_separately_in_one_session():
    w = World()
    zero = w.freeze(T0, w.preds(workloads=(W1,)))
    again = w.freeze(T0 + dt.timedelta(minutes=5), w.preds(workloads=(W2,)))
    assert zero.freeze_id != again.freeze_id
    assert w.led.remote_head() == again.commit


def test_the_same_freeze_id_is_still_refused():
    w = World()
    w.freeze(T0)
    with pytest.raises(FreezeError, match="append-only"):
        w.freeze(T0, w.preds(workloads=(W2,)))
