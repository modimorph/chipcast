"""Regression tests for review P1-3: a pc4090 measurement cannot settle a target-chip freeze as T1.

Each test fails on 25dfb8a (E3: chip=h100_sxm, provider=pc4090 got tier T1 and ok=True).
"""

from __future__ import annotations

import pytest
from conftest import measurement_dict
from ledger_support import T0, World, no_socket  # noqa: F401
from pydantic import ValidationError

from chipcast.schema import Measurement
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


def pc_job(provider: str) -> dict:
    return {"provider": provider, "job_id": "x", "api": "x"}


def test_schema_ties_pc4090_to_the_rtx4090():
    ok = measurement_dict(
        chip="rtx4090",
        provider="pc4090",
        order_witness="self",
        provider_job=pc_job("pc4090"),
    )
    Measurement.model_validate(ok)
    for over in (
        {"chip": "h100_sxm"},  # pc4090 provider, target chip
        {
            "provider": "modal",
            "provider_job": pc_job("modal"),
            "order_witness": "provider",
        },
    ):
        bad = {**ok, **over}
        with pytest.raises(ValidationError, match="pc4090 and chip rtx4090"):
            Measurement.model_validate(bad)


def test_e3_pc4090_line_on_an_h100_freeze_is_not_a_valid_t1_record():
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider="pc4090",
        provider_start=None,
        end=T0.replace(minute=10),
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    names = {c.name: c.ok for c in res.checks}
    assert not res.ok
    assert names["order"] is False and names["workload_env"] is False
    assert res.tier == "T0"  # never T1, even when the freeze is for an H100


def test_a_rented_provider_cannot_measure_the_rtx4090():
    w = World()
    fr = w.freeze(T0, w.preds(chip="rtx4090"), chip="rtx4090")
    w.measure(
        fr,
        chip="rtx4090",
        provider="modal",
        provider_start=T0.replace(minute=2),
        end=T0.replace(minute=10),
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    names = {c.name: c.ok for c in res.checks}
    assert not res.ok and names["order"] is False
    detail = next(c.detail for c in res.checks if c.name == "order")
    assert "cannot measure the rtx4090" in detail
