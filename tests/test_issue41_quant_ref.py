"""Issue #41: the NumPy Q8_0 / Q4_K reference of the quantized GEMV bench against plain Python ggml loops (no torch, no GPU)."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))


def _q4k_scale_min_py(j: int, q: bytes) -> tuple[int, int]:
    if j < 4:
        return q[j] & 63, q[j + 4] & 63
    return (q[j + 4] & 0xF) | ((q[j - 4] >> 6) << 4), (q[j + 4] >> 4) | (
        (q[j] >> 6) << 4
    )


def _q4k_block_py(block: bytes) -> list[float]:
    d, dmin = struct.unpack("<ee", block[:4])
    scales, qs = block[4:16], block[16:]
    out: list[float] = []
    for c in range(4):
        sc1, m1 = _q4k_scale_min_py(2 * c, scales)
        sc2, m2 = _q4k_scale_min_py(2 * c + 1, scales)
        chunk = qs[32 * c : 32 * c + 32]
        out += [d * sc1 * (b & 0xF) - dmin * m1 for b in chunk]
        out += [d * sc2 * (b >> 4) - dmin * m2 for b in chunk]
    return out


def test_numpy_q4_k_matches_a_plain_python_ggml_loop():
    np = pytest.importorskip("numpy")
    import quant_ref as R

    qs, sc, d, dmin = R.random_q4_k(np.random.default_rng(7), 3, 512)
    sc[0, 0, :] = [255, 192, 63, 1, 128, 64, 7, 200, 0xAB, 0x5C, 0xF0, 0x0F]
    got = R.q4_k_dequant(qs, sc, d, dmin)
    blocks = R.q4_k_blocks(qs, sc, d, dmin)
    for r in range(3):
        for s in range(2):
            want = _q4k_block_py(blocks[r, s].tobytes())
            assert got[r, 256 * s : 256 * (s + 1)].tolist() == pytest.approx(
                want, rel=1e-6
            )


def test_numpy_q8_0_matches_a_plain_python_loop():
    np = pytest.importorskip("numpy")
    import quant_ref as R

    qs, d = R.random_q8_0(np.random.default_rng(3), 2, 64)
    got = R.q8_0_dequant(qs, d)
    for r in range(2):
        for i in range(64):
            assert got[r, i] == pytest.approx(float(d[r, i // 32]) * int(qs[r, i]))
