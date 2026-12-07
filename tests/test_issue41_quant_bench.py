"""Issue #41: the NumPy reference against gguf-py, and quantized GEMV rows routed to bench/quant_gemv.py (no torch, no GPU)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))


def test_numpy_reference_matches_gguf_py():
    np = pytest.importorskip("numpy")
    gq = pytest.importorskip("gguf.quants")
    import quant_ref as R
    from gguf.constants import GGMLQuantizationType as T

    rng = np.random.default_rng(11)
    qs, d = R.random_q8_0(rng, 4, 1024)
    ref = gq.dequantize(R.q8_0_blocks(qs, d).reshape(4, -1), T.Q8_0)
    assert np.array_equal(R.q8_0_dequant(qs, d), ref)
    parts = R.random_q4_k(rng, 4, 1024)
    ref = gq.dequantize(R.q4_k_blocks(*parts).reshape(4, -1), T.Q4_K)
    assert np.array_equal(R.q4_k_dequant(*parts), ref)


def test_quantized_gemv_rows_route_to_the_quant_bench():
    pytest.importorskip("numpy")
    import run_suite

    for dt in ("fp8", "q8_0", "q4_k"):
        assert (
            run_suite.builder_for({"kind": "gemv", "dtype": dt}).__module__
            == "quant_gemv"
        )
    assert (
        run_suite.builder_for({"kind": "gemv", "dtype": "bf16"}).__module__
        == "decode_gemv"
    )
