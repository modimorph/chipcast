"""Regression tests for review P1-6: the rough-prior precondition must fail closed.

Each test fails on 25dfb8a (expected_instr_class was optional; unknown never violated).
"""

from __future__ import annotations

import pytest
from conftest import prediction_dict
from ledger_support import T0, World, no_socket  # noqa: F401
from pydantic import ValidationError

from chipcast.schema import make_prediction
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


def eff(expected: str | None):
    inputs = {
        "src_card": "a",
        "dst_card": "b",
        "history_cutoff_utc": "2026-11-17T10:00:00Z",
    }
    if expected is not None:
        inputs["expected_instr_class"] = expected
    return prediction_dict(
        predictor={"name": "eff_transfer", "version": "x", "tier": "rough_prior"},
        slice="in",
        instr_match="same",
        precondition_reasons=[],
        inputs=inputs,
    )


def test_rough_prior_without_expected_instr_class_is_refused():
    with pytest.raises(ValidationError, match="expected_instr_class"):
        make_prediction(eff(None))
    make_prediction(eff("mma_sync"))  # stating it is enough


def test_other_tiers_may_still_omit_it():
    make_prediction(prediction_dict())  # baseline spec_roofline, no expected class


@pytest.mark.parametrize(
    ("kernels", "expected_violation"),
    [
        (None, True),  # wgmma kernel vs expected mma_sync: differs
        ([], True),  # no kernel trace at all: unknown
        (
            [
                {
                    "name": "k",
                    "grid": [1, 1, 1],
                    "block": [1, 1, 1],
                    "instr_class": "unknown",
                }
            ],
            True,
        ),
        (
            [
                {
                    "name": "k",
                    "grid": [1, 1, 1],
                    "block": [1, 1, 1],
                    "instr_class": "mma_sync",
                }
            ],
            False,
        ),
    ],
)
def test_unknown_or_differing_kernels_violate_the_rough_prior_precondition(
    kernels, expected_violation
):
    w = World()
    fr = w.freeze(T0, [make_prediction(eff("mma_sync"))])
    w.measure(
        fr,
        provider_start=T0.replace(minute=2),
        end=T0.replace(minute=10),
        kernels=kernels,
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert res.precondition_violated is expected_violation
    assert res.ok  # a violated precondition is a valid record, flagged
