"""CC4: the autoregressive answer_ms branch of decode_budget for the ParityBench Qwen lanes, its rows in suite pb1llm, abstentions, and the FLUNG pb1llm rows unchanged."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from chipcast.loop import predict
from chipcast.pb_suite import (
    PB_FAMILIES,
    pb1llm_workloads,
    pb1qwen_workloads,
)
from chipcast.predictors import ar_decode as ar
from chipcast.workloads import load_suite

ROOT = Path(__file__).resolve().parents[1]
FLUNG_PB1LLM_AT_CC2 = {
    "pb1llm.flung8b.bf16.default.inventory.answer_ms": 1134,
    "pb1llm.flung8b.bf16.default.gpuqueue.answer_ms": 1169,
    "pb1llm.flung8b.bf16.default.kvtxn.answer_ms": 1134,
    "pb1llm.flung8b.bf16.fast32es.inventory.answer_ms": 868,
    "pb1llm.flung8b.bf16.fast32es.gpuqueue.answer_ms": 894,
    "pb1llm.flung8b.bf16.fast32es.kvtxn.answer_ms": 868,
}


def preds(suite: str):
    out, abst = predict(
        ROOT, "rtx4090", suite=suite, predictors=("decode_budget",), version="test"
    )
    return {p.workload_id: p for p in out}, abst


def test_six_qwen_rows_with_fixed_ids():
    ids = sorted(w.workload_id for w in pb1qwen_workloads())
    want = sorted(
        f"pb1qwen.qwen4_35b_a3b.iq4_xs.{s}.{f}.answer_ms"
        for s in ("nospec", "mtp2")
        for f in PB_FAMILIES
    )
    assert ids == want
    for w in pb1qwen_workloads():
        assert w.params["decode_style"] == "ar" and w.params["metric"] == "answer_ms"
        assert w.params["spec"] in ar.AR_PRIORS and w.dtype is None


def test_suite_files_match_the_generator():
    for name, gen in (("pb1qwen", pb1qwen_workloads()), ("pb1llm", pb1llm_workloads())):
        on_disk = sorted(
            w.workload_id for w in load_suite(ROOT / "suites" / f"{name}.yaml")
        )
        assert on_disk == sorted(w.workload_id for w in gen) and len(on_disk) == 6


def test_answer_formula_at_prior_midpoints():
    d = {k: (a + b) / 2 for k, (a, b) in ar.AR_PRIORS["none"].items()}
    got = ar.answer_ms(d, 420, 75)
    want = (
        d["ttft_base_ms"]
        + d["prefill_ms_per_token"] * 420
        + 74 * d["decode_ms_per_token"]
        + d["tail_ms"]
    )
    assert math.isclose(got, want) and 650 < got < 800


def test_qwen_predictions_ordered_and_mtp_faster():
    p, abst = preds("pb1qwen")
    assert not abst and len(p) == 6
    for fam in PB_FAMILIES:
        nos = p[f"pb1qwen.qwen4_35b_a3b.iq4_xs.nospec.{fam}.answer_ms"]
        mtp = p[f"pb1qwen.qwen4_35b_a3b.iq4_xs.mtp2.{fam}.answer_ms"]
        for x in (nos, mtp):
            assert x.low < x.point < x.high and x.metric.name == "answer_ms"
        assert mtp.point < nos.point


def test_flung_pb1llm_rows_unchanged():
    p, _ = preds("pb1llm")
    for wid, point in FLUNG_PB1LLM_AT_CC2.items():
        assert round(p[wid].point) == point


def test_deterministic():
    a = ar.simulate_ar("mtp2", 420, 30, 120, 256)
    b = ar.simulate_ar("mtp2", 420, 30, 120, 256)
    assert a == b and len(a) == ar.AR_DRAWS


def test_budget_caps_the_reply():
    capped = ar.simulate_ar("none", 400, 300, 400, 256)
    full = ar.simulate_ar("none", 400, 256, 256, 256)
    assert math.isclose(capped[len(capped) // 2], full[len(full) // 2], rel_tol=0.02)


@pytest.mark.parametrize(
    "spec,lo,hi", [("mtp9", 30, 120), ("none", 0, 10), ("none", 50, 20)]
)
def test_bad_inputs_raise(spec, lo, hi):
    with pytest.raises(ValueError):
        ar.simulate_ar(spec, 400, lo, hi, 256)


def test_ar_row_with_another_metric_or_spec_abstains():
    from chipcast.cards import load_card
    from chipcast.predictors.base import Context
    from chipcast.predictors.decode_budget import DecodeBudget

    card = load_card(ROOT / "cards" / "rtx4090.yaml")
    w = pb1qwen_workloads()[0]
    bad_metric = w.model_copy(update={"params": {**w.params, "metric": "tok_s"}})
    bad_spec = w.model_copy(update={"params": {**w.params, "spec": "dflash"}})
    for wl in (bad_metric, bad_spec):
        est, ab = DecodeBudget().predict(
            Context(workload=wl, src_card=card, dst_card=card, src_obs=None)
        )
        assert est is None and ab is not None
