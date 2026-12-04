"""Issue #88: the `llm_decode` kind, suite llm1 and the `decode_budget` predictor."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from chipcast.cards import load_card
from chipcast.llm_suite import flung_tally, llm1_workloads, metric_of
from chipcast.loop import LLM_PREDICTORS, PREDICTORS, predict
from chipcast.predictors import decode_budget as db
from chipcast.predictors.base import Context
from chipcast.schema import Workload
from chipcast.workloads import load_suite, render_v1

ROOT = Path(__file__).resolve().parents[1]
CARD = load_card(ROOT / "cards" / "rtx4090.yaml")
BY_ID = {w.workload_id: w for w in llm1_workloads()}
W = "llm1.flung8b.bf16.default.code_write.tok_s"
GEMM = Workload.model_validate(
    {"workload_id": "g", "suite": "v0", "kind": "gemm", "class": "transferable"}
)


def run(w: Workload):
    return db.DecodeBudget().predict(Context(w, CARD, CARD, None))


def edit(**params) -> Workload:
    return BY_ID[W].model_copy(update={"params": {**BY_ID[W].params, **params}})


def test_suite_file_tally_and_metric():
    assert (ROOT / "suites/llm1.yaml").read_text() == render_v1(
        "llm1", llm1_workloads()
    )
    ws = load_suite(ROOT / "suites/llm1.yaml")
    assert len({w.workload_id for w in ws}) == 24 and {w.kind for w in ws} == {
        "llm_decode"
    }
    t = flung_tally()
    total = t["weight_bytes"] + 2 * t["head_bytes"]
    assert abs(total - 18_064_204_440) / 18_064_204_440 < 0.001
    assert t["kv_bytes_per_token"] == 3 * 34 * 2 * 3584 * 2
    assert metric_of(BY_ID[W]) == {"name": "tok_s", "better": "higher"}
    assert metric_of(BY_ID[W.replace("tok_s", "ttft_ms")])["better"] == "lower"
    assert metric_of(GEMM) == {"name": "time_ms", "better": "lower"}
    with pytest.raises(ValueError, match="metric must be one of"):
        metric_of(edit(metric="joules"))


def test_predict_records_and_registries():
    assert (
        set(LLM_PREDICTORS) == {"decode_budget"} and "decode_budget" not in PREDICTORS
    )
    preds, abst = predict(ROOT, "rtx4090", "llm1", ("decode_budget",), version="t")
    assert len(preds) == 20 and len(abst) == 4
    assert all(
        ".long_ctx." in a.workload_id and a.failed_checks == ["context"] for a in abst
    )
    for p in preds:
        assert p.low <= p.point <= p.high and p.interval == 0.8
        assert p.metric.name == p.workload_id.rsplit(".", 1)[1] and p.slice == "out"
    v0, _ = predict(ROOT, "rtx4090", "v0", ("spec_roofline",), version="t")
    assert {p.metric.name for p in v0} == {"time_ms"}


def test_deterministic_ordered_and_below_the_speed_of_light():
    a, _ = run(BY_ID[W])
    assert a == run(BY_ID[W])[0]
    assert run(BY_ID[W.replace("default", "fast32es")])[0].point > a.point
    assert a.high < 320 / (3 * (128 / 4.8 + 1) * 17.9e-3)


def test_formula_with_pinned_priors():
    d = {k: 1.0 for k in db.PRIORS}
    d |= {
        "gpu_us_per_op": 0.0,
        "host_us_per_op": 0.0,
        "overlap_loss": 0.0,
        "sort_ms": 0.0,
    }
    w = edit(prompt_tokens=100, kv_bytes_per_token=0, sampler_bytes=0)
    fwd = (w.params["weight_bytes"] + w.params["head_bytes"]) / 1e12 * 1e3
    tok_s, ttft = db.one_prompt(w, d, 1000.0, 20.0, 1000.0)
    assert math.isclose(ttft, 21 * fwd)
    assert math.isclose(tok_s, 320 / ((fwd + 60 * fwd + 2 * fwd) / 1e3))
    assert math.isclose(
        db.one_prompt(w, d, 1000.0, 20.0, 60.0)[0], 60 / (21 * fwd / 1e3)
    )
    d |= {"host_us_per_op": 100.0}
    assert math.isclose(
        db.forward_ms(w, d, 1e9, 0.0), w.params["ops_per_forward"] * 0.1
    )


@pytest.mark.parametrize(
    ("w", "check", "text"),
    [
        (edit(decode_style="autoregressive"), "inputs", "only flow_block"),
        (edit(steps="many"), "inputs", "not a number"),
        (edit(prompt_tokens=16300), "context", "over the 16384-token context"),
        (GEMM, "inputs", "not llm_decode"),
    ],
)
def test_abstains(w, check, text):
    est, ab = run(w)
    assert est is None and ab.failed_checks == [check] and text in ab.reasons[0]
