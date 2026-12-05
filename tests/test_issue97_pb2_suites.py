"""Issue #97: suites pb2qwen and pb2llm for the ParityBench protocol v2 lanes, their token inputs, their decode_budget predictions, and the v1 suites unchanged."""

from __future__ import annotations

from pathlib import Path

import pytest

from chipcast.loop import predict
from chipcast.pb_suite import (
    PB2_DEV_OPS,
    PB2_FAMILIES,
    PB2_MAX_NEW_TOKENS,
    QWEN_FAMILIES,
    pb2llm_workloads,
    pb2qwen_workloads,
)
from chipcast.workloads import load_suite

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("inventory", "gpuqueue", "kvtxn")
PB2_TOKENS = {
    "inventory": (348, 125, 391),
    "gpuqueue": (516, 95, 381),
    "kvtxn": (292, 117, 394),
}
PB2QWEN_POINTS = {
    "nospec.inventory": 2009,
    "nospec.gpuqueue": 1890,
    "nospec.kvtxn": 1983,
    "mtp2.inventory": 1521,
    "mtp2.gpuqueue": 1444,
    "mtp2.kvtxn": 1499,
}
PB2LLM_POINTS = {
    "default.inventory": 2654,
    "default.gpuqueue": 2581,
    "default.kvtxn": 2635,
    "fast32es.inventory": 1994,
    "fast32es.gpuqueue": 1953,
    "fast32es.kvtxn": 1980,
}
PB1QWEN_POINTS_AT_CC4 = {
    "nospec.inventory": 561,
    "nospec.gpuqueue": 626,
    "nospec.kvtxn": 433,
    "mtp2.inventory": 478,
    "mtp2.gpuqueue": 534,
    "mtp2.kvtxn": 384,
}
PB1LLM_POINTS_AT_CC2 = {
    "default.inventory": 1134,
    "default.gpuqueue": 1169,
    "default.kvtxn": 1134,
    "fast32es.inventory": 868,
    "fast32es.gpuqueue": 894,
    "fast32es.kvtxn": 868,
}


def points(suite: str) -> dict[str, object]:
    out, abst = predict(
        ROOT, "rtx4090", suite=suite, predictors=("decode_budget",), version="test"
    )
    assert not abst
    return {p.workload_id: p for p in out}


def test_token_inputs_follow_the_rule():
    assert PB2_FAMILIES == PB2_TOKENS
    for fam in FAMILIES:
        v1_prompt, compact, indented = QWEN_FAMILIES[fam]
        ops_min, ops_max = PB2_DEV_OPS[fam]
        prompt, lo, hi = PB2_FAMILIES[fam]
        assert prompt == v1_prompt + 18
        assert lo == 12 * ops_min + compact
        assert hi == min(1024, round(28.4 * ops_max + indented))


def test_twelve_rows_with_fixed_ids_and_v2_params():
    rows = pb2qwen_workloads() + pb2llm_workloads()
    want = sorted(
        [
            f"pb2qwen.qwen4_35b_a3b.iq4_xs.{s}.{f}.answer_ms"
            for s in ("nospec", "mtp2")
            for f in FAMILIES
        ]
        + [
            f"pb2llm.flung8b.bf16.{s}.{f}.answer_ms"
            for s in ("default", "fast32es")
            for f in FAMILIES
        ]
    )
    assert sorted(w.workload_id for w in rows) == want
    for w in rows:
        assert w.params["max_new_tokens"] == PB2_MAX_NEW_TOKENS == 1024
        assert "protocol/v2" in w.params["measure"]
        assert "protocol/v2" in w.params["prompt_basis"]
        assert w.params["family"].endswith(".pb2")
        assert w.params["held_out"] == "yes"


def test_suite_files_match_the_generator():
    for name, gen in (("pb2qwen", pb2qwen_workloads()), ("pb2llm", pb2llm_workloads())):
        on_disk = load_suite(ROOT / "suites" / f"{name}.yaml")
        assert [w.model_dump() for w in on_disk] == [w.model_dump() for w in gen]


def test_pb2qwen_points_pinned_and_mtp_faster():
    p = points("pb2qwen")
    for key, point in PB2QWEN_POINTS.items():
        x = p[f"pb2qwen.qwen4_35b_a3b.iq4_xs.{key}.answer_ms"]
        assert round(x.point) == point and x.low < x.point < x.high
    for fam in FAMILIES:
        assert PB2QWEN_POINTS[f"mtp2.{fam}"] < PB2QWEN_POINTS[f"nospec.{fam}"]


def test_pb2llm_points_pinned_and_32_steps_faster():
    p = points("pb2llm")
    for key, point in PB2LLM_POINTS.items():
        x = p[f"pb2llm.flung8b.bf16.{key}.answer_ms"]
        assert round(x.point) == point and x.low < x.point < x.high
    for fam in FAMILIES:
        assert PB2LLM_POINTS[f"fast32es.{fam}"] < PB2LLM_POINTS[f"default.{fam}"]


@pytest.mark.parametrize(
    "suite,pinned,model",
    [
        ("pb1qwen", PB1QWEN_POINTS_AT_CC4, "qwen4_35b_a3b.iq4_xs"),
        ("pb1llm", PB1LLM_POINTS_AT_CC2, "flung8b.bf16"),
    ],
)
def test_v1_suites_unchanged(suite, pinned, model):
    p = points(suite)
    for key, point in pinned.items():
        assert round(p[f"{suite}.{model}.{key}.answer_ms"].point) == point
    for w in load_suite(ROOT / "suites" / f"{suite}.yaml"):
        assert w.params["max_new_tokens"] == 256


def test_v2_points_above_v1_points():
    for key, point in PB2QWEN_POINTS.items():
        assert point > 2 * PB1QWEN_POINTS_AT_CC4[key]
    for key, point in PB2LLM_POINTS.items():
        assert point > 1.5 * PB1LLM_POINTS_AT_CC2[key]
