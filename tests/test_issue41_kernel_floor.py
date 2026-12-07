"""Issue #41: the kernel_floor predictor, quantized GEMV bytes and suite c4q (no torch, no GPU)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from chipcast.cards import load_card
from chipcast.predictors.base import Context
from chipcast.predictors.kernel_floor import (
    EAGER_FLOOR_US,
    GRAPH_FLOOR_US,
    KernelFloor,
    kernel_floor_ms,
)
from chipcast.predictors.spec_roofline import roofline_ms
from chipcast.schema import ALLOWED_PREDICTORS, Workload
from chipcast.workloads import analytic, c4q_workloads, family, render_v1

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH))

import common

CARD = load_card(ROOT / "cards" / "rtx4090.yaml")


def wl(kind: str, dtype: str | None, **params) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": "t",
            "suite": "t",
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def ctx(w: Workload) -> Context:
    return Context(workload=w, src_card=CARD, dst_card=CARD, src_obs=None)


def test_allowed_as_candidate():
    assert ("kernel_floor", "candidate") in ALLOWED_PREDICTORS
    assert KernelFloor.name == "kernel_floor" and KernelFloor.tier == "candidate"


def test_floor_adds_n_kernels_times_the_eager_floor():
    w = wl("attn_decode", "bf16", batch=1, kv_len=2048, heads_q=32, heads_kv=8,
           head_dim=128, kernels=2)  # fmt: skip
    assert kernel_floor_ms(w, CARD) == pytest.approx(
        roofline_ms(w, CARD) + 2 * EAGER_FLOOR_US * 1e-3, rel=1e-12
    )
    est, ab = KernelFloor().predict(ctx(w))
    assert ab is None and est.point == pytest.approx(kernel_floor_ms(w, CARD))


def test_graph_timing_and_graph_mode_use_the_graph_floor():
    w = wl("gemv", "bf16", m=1, n=4096, k=4096)
    base = roofline_ms(w, CARD)
    assert kernel_floor_ms(w, CARD, "graph") == pytest.approx(
        base + GRAPH_FLOOR_US * 1e-3
    )
    wg = wl("gemv", "bf16", m=1, n=4096, k=4096, mode="graph")
    assert kernel_floor_ms(wg, CARD) == pytest.approx(base + GRAPH_FLOOR_US * 1e-3)
    assert (EAGER_FLOOR_US, GRAPH_FLOOR_US) == (8.1, 0.8)


@pytest.mark.parametrize("bad", [0, -1, 1.5, "2"])
def test_bad_kernel_count_abstains(bad):
    est, ab = KernelFloor().predict(
        ctx(wl("gemv", "bf16", m=1, n=64, k=64, kernels=bad))
    )
    assert est is None and "kernels" in ab.reasons[0]


def test_launch_abstains_like_spec_roofline():
    est, ab = KernelFloor().predict(ctx(wl("launch", None, family="launch")))
    assert est is None and "roofline does not apply" in ab.reasons[0]


def test_unknown_timing_is_refused():
    with pytest.raises(ValueError, match="timing"):
        KernelFloor("hybrid")


def test_quantized_gemv_bytes_follow_the_ggml_blocks():
    a = analytic(wl("gemv", "q8_0", m=1, n=1024, k=4096))
    assert a.flops == 2.0 * 1024 * 4096
    assert a.bytes == 4096 * 2 + 1024 * (4096 // 32) * 34 + 1024 * 2
    b = analytic(wl("gemv", "q4_k", m=1, n=1024, k=4096))
    assert b.bytes == 4096 * 2 + 1024 * (4096 // 256) * 144 + 1024 * 2


def test_quantized_formats_refuse_gemm_and_partial_blocks():
    with pytest.raises(ValueError, match="kind gemv only"):
        analytic(wl("gemm", "q4_k", m=16, n=1024, k=4096))
    with pytest.raises(ValueError, match="multiple of the q4_k block"):
        analytic(wl("gemv", "q4_k", m=1, n=1024, k=4096 + 32))


def test_suite_c4q_shape_and_file():
    ws = c4q_workloads()
    assert len(ws) == 51
    fams = {family(w) for w in ws}
    assert len(fams) == 6
    assert (ROOT / "suites" / "c4q.yaml").read_text("utf-8") == render_v1("c4q", ws)
    for w in ws:
        assert common.analytic(w.dump()) == (analytic(w).flops, analytic(w).bytes)
        assert not common.needs_freeze(w.dump()), w.workload_id
        est, ab = KernelFloor().predict(ctx(w))
        assert ab is None and est.point > roofline_ms(w, CARD)
