"""Held-out suites pb1 and pb1llm (CC2): IDs, counts, shapes, generated files, the answer_ms branch, and llm1 predictions unchanged from commit a46270d."""

from __future__ import annotations

import math
from pathlib import Path

from chipcast.llm_suite import llm1_workloads, metric_of
from chipcast.loop import predict
from chipcast.pb_suite import (
    PB1_SHAPES,
    PB_FAMILIES,
    pb1_workloads,
    pb1llm_workloads,
)
from chipcast.predictors import decode_budget as db
from chipcast.workloads import load_suite, render_v1, v0_workloads

ROOT = Path(__file__).resolve().parents[1]
LLM1_AT_A46270D = {
    "llm1.flung8b.bf16.default.code_edit.tok_s": (
        95.99761488453024,
        72.48501545486141,
        125.22157307303873,
    ),
    "llm1.flung8b.bf16.default.code_edit.ttft_ms": (
        1099.9087583949406,
        862.5041118583405,
        1441.8861899925284,
    ),
    "llm1.flung8b.bf16.default.code_write.tok_s": (
        101.23144532158048,
        76.45054713528239,
        131.87455502179162,
    ),
    "llm1.flung8b.bf16.default.code_write.ttft_ms": (
        1032.8619469970758,
        797.8677895767343,
        1370.5018072139565,
    ),
    "llm1.flung8b.bf16.default.prose.tok_s": (
        100.4975210280181,
        75.56751420100434,
        131.3131239897116,
    ),
    "llm1.flung8b.bf16.default.prose.ttft_ms": (
        1032.8567640877282,
        797.8594084440283,
        1370.4935355796683,
    ),
    "llm1.flung8b.bf16.default.thinking.tok_s": (
        117.14078333935922,
        87.98146033884197,
        152.7849408575311,
    ),
    "llm1.flung8b.bf16.default.thinking.ttft_ms": (
        1032.8515811783805,
        797.8510273113222,
        1370.4852639453802,
    ),
    "llm1.flung8b.bf16.default.tool_call.tok_s": (
        64.5092937799119,
        43.595492889546236,
        92.59287433873182,
    ),
    "llm1.flung8b.bf16.default.tool_call.ttft_ms": (
        1168.3003025101034,
        927.0851677100981,
        1512.1274819365603,
    ),
    "llm1.flung8b.bf16.fast32es.code_edit.tok_s": (
        128.03449285795972,
        97.071301728404,
        166.49404899367767,
    ),
    "llm1.flung8b.bf16.fast32es.code_edit.ttft_ms": (
        834.9089231291603,
        658.9951904573712,
        1087.1827154709413,
    ),
    "llm1.flung8b.bf16.fast32es.code_write.tok_s": (
        135.74816819587153,
        102.75306821519455,
        176.404783723555,
    ),
    "llm1.flung8b.bf16.fast32es.code_write.ttft_ms": (
        769.9633238646019,
        596.4008406188876,
        1019.2575244982144,
    ),
    "llm1.flung8b.bf16.fast32es.prose.tok_s": (
        134.74511689114507,
        101.60456027749197,
        175.74045263101283,
    ),
    "llm1.flung8b.bf16.fast32es.prose.ttft_ms": (
        769.9551209172004,
        596.3921419412926,
        1019.2492394951062,
    ),
    "llm1.flung8b.bf16.fast32es.thinking.tok_s": (
        157.09281148377437,
        118.34219230648247,
        204.19469405841625,
    ),
    "llm1.flung8b.bf16.fast32es.thinking.ttft_ms": (
        769.946917969799,
        596.3834432636975,
        1019.2409544919982,
    ),
    "llm1.flung8b.bf16.fast32es.tool_call.tok_s": (
        84.07929890873407,
        57.05877798231271,
        119.6653150991572,
    ),
    "llm1.flung8b.bf16.fast32es.tool_call.ttft_ms": (
        900.6552116335877,
        721.6520746477937,
        1155.7150322487473,
    ),
}
LLM1_ABSTAINED = 4


def shapes(ws):
    return {(w.params["n"], w.params["k"]) for w in ws if w.kind == "gemv"}


def test_pb1_ids_params_and_files():
    ws = pb1_workloads()
    assert [w.workload_id for w in ws] == [
        "pb1.decode_gemv.9600x3584",
        "pb1.decode_gemv.3584x9600",
        "pb1.decode_gemv.3584x3584",
    ]
    for w in ws:
        n, k = w.workload_id.rsplit(".", 1)[1].split("x")
        assert (w.kind, w.klass, w.dtype, w.suite) == (
            "gemv",
            "transferable",
            "bf16",
            "pb1",
        )
        assert w.params["m"] == 1 and (w.params["n"], w.params["k"]) == (int(n), int(k))
        assert w.params["family"] == f"decode_gemv.flung8b.{n}x{k}"
        assert (
            w.params["held_out"] == "yes"
            and "50 CUDA-event-timed reps" in w.params["measure"]
        )
    assert (ROOT / "suites/pb1.yaml").read_text() == render_v1("pb1", ws)
    assert len(load_suite(ROOT / "suites/pb1.yaml")) == 3


def test_pb1_shapes_absent_from_every_other_suite():
    mine = set(PB1_SHAPES)
    assert mine == {(9600, 3584), (3584, 9600), (3584, 3584)}
    others = list(v0_workloads())
    for path in sorted((ROOT / "suites").glob("*.yaml")):
        if path.stem not in {"pb1", "pb1llm"}:
            others += load_suite(path)
    assert not mine & shapes(others)
    ids = {w.workload_id for w in others}
    assert not ids & {w.workload_id for w in pb1_workloads() + pb1llm_workloads()}


def test_pb1llm_ids_params_and_files():
    ws = pb1llm_workloads()
    expected = {
        f"pb1llm.flung8b.bf16.{s}.{f}.answer_ms"
        for s in ("default", "fast32es")
        for f in PB_FAMILIES
    }
    assert {w.workload_id for w in ws} == expected and len(ws) == 6
    for w in ws:
        _, _, _, setting, fam, _ = w.workload_id.split(".")
        p = w.params
        assert (w.kind, w.suite, p["metric"]) == ("llm_decode", "pb1llm", "answer_ms")
        assert p["family"] == f"llm_decode.flung8b.{setting}.pb1"
        assert (
            p["lane"] == {"default": "flung-default", "fast32es": "flung-32es"}[setting]
        )
        assert (
            p["prompt_tokens"],
            p["reply_tokens_lo"],
            p["reply_tokens_hi"],
        ) == PB_FAMILIES[fam]
        assert (p["max_new_tokens"], p["block_tokens"]) == (256, 128)
        assert (p["steps"], p["stable_stop"]) == (
            (64, 4) if setting == "default" else (32, 4)
        )
        assert p["nfe_per_block"] == round(
            128 / (4.8 if setting == "default" else 6.5), 4
        )
        assert (
            "assumed" in p["prompt_basis"] and "t_done_ns - t_send_ns" in p["measure"]
        )
        assert metric_of(w) == {"name": "answer_ms", "better": "lower"}
    assert (ROOT / "suites/pb1llm.yaml").read_text() == render_v1("pb1llm", ws)


def test_llm1_predictions_unchanged():
    preds, abst = predict(ROOT, "rtx4090", "llm1", ("decode_budget",), version="t")
    assert len(abst) == LLM1_ABSTAINED and len(llm1_workloads()) == 24
    assert {w.params["metric"] for w in llm1_workloads()} == {"tok_s", "ttft_ms"}
    assert {p.workload_id: (p.point, p.low, p.high) for p in preds} == LLM1_AT_A46270D


def test_answer_ms_branch_returns_total_time():
    w = pb1llm_workloads()[0]
    d = {k: 1.0 for k in db.PRIORS}
    d |= {
        "gpu_us_per_op": 0.0,
        "host_us_per_op": 0.0,
        "overlap_loss": 0.0,
        "sort_ms": 0.0,
    }
    w = w.model_copy(
        update={"params": {**w.params, "kv_bytes_per_token": 0, "sampler_bytes": 0}}
    )
    fwd = (w.params["weight_bytes"] + w.params["head_bytes"]) / 1e12 * 1e3
    nfe = 20.0
    tok_s, ttft, t = db.one_prompt_timed(w, d, 1000.0, nfe, 1000.0)
    assert math.isclose(t, (4 + 2 * nfe + 1) * fwd)
    assert math.isclose(tok_s, 256 / (t / 1e3)) and ttft < t
    assert db.one_prompt(w, d, 1000.0, nfe, 1000.0) == (tok_s, ttft)


def test_predict_counts_and_plausible_answer_ms():
    preds, abst = predict(ROOT, "rtx4090", "pb1llm", ("decode_budget",), version="t")
    assert len(preds) == 6 and not abst
    for p in preds:
        assert p.metric.name == "answer_ms" and p.metric.better == "lower"
        assert 500 < p.low <= p.point <= p.high < 3000
    by = {p.workload_id.split(".")[3]: p.point for p in preds}
    assert by["fast32es"] < by["default"]
    gemv, _ = predict(ROOT, "rtx4090", "pb1", ("spec_roofline",), version="t")
    assert len(gemv) == 3 and {p.metric.name for p in gemv} == {"time_ms"}
