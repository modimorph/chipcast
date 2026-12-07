"""NumPy reference for the quantized GEMV bench (issue #41): ggml Q8_0 and Q4_K dequantization from a split (struct-of-arrays) layout, plus packing into ggml's block bytes for an independent check against gguf-py."""

from __future__ import annotations

import numpy as np

Q8_BLOCK = 32
QK_K = 256


def q8_0_dequant(qs: np.ndarray, d: np.ndarray) -> np.ndarray:
    rows, k = qs.shape
    q = qs.astype(np.float32).reshape(rows, k // Q8_BLOCK, Q8_BLOCK)
    return (q * d.astype(np.float32)[:, :, None]).reshape(rows, k)


def q4_k_scale_min(sc: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    b = sc.astype(np.int32)
    scale = np.empty(b.shape[:-1] + (8,), dtype=np.int32)
    mins = np.empty_like(scale)
    for j in range(8):
        if j < 4:
            scale[..., j] = b[..., j] & 63
            mins[..., j] = b[..., j + 4] & 63
        else:
            scale[..., j] = (b[..., j + 4] & 0xF) | ((b[..., j - 4] >> 6) << 4)
            mins[..., j] = (b[..., j + 4] >> 4) | ((b[..., j] >> 6) << 4)
    return scale, mins


def q4_k_dequant(
    qs: np.ndarray, sc: np.ndarray, d: np.ndarray, dmin: np.ndarray
) -> np.ndarray:
    rows, nsb = d.shape
    b = qs.astype(np.int32).reshape(rows, nsb, 4, 32)
    q = np.stack([b & 0xF, b >> 4], axis=3).reshape(rows, nsb, 8, 32)
    scale, mins = q4_k_scale_min(sc)
    dd = d.astype(np.float32)[:, :, None] * scale.astype(np.float32)
    mm = dmin.astype(np.float32)[:, :, None] * mins.astype(np.float32)
    y = dd[..., None] * q.astype(np.float32) - mm[..., None]
    return y.reshape(rows, nsb * QK_K)


def q8_0_blocks(qs: np.ndarray, d: np.ndarray) -> np.ndarray:
    rows, k = qs.shape
    nb = k // Q8_BLOCK
    out = np.empty((rows, nb, 34), dtype=np.uint8)
    out[:, :, :2] = d.astype(np.float16).view(np.uint8).reshape(rows, nb, 2)
    out[:, :, 2:] = qs.astype(np.int8).view(np.uint8).reshape(rows, nb, 32)
    return out


def q4_k_blocks(
    qs: np.ndarray, sc: np.ndarray, d: np.ndarray, dmin: np.ndarray
) -> np.ndarray:
    rows, nsb = d.shape
    out = np.empty((rows, nsb, 144), dtype=np.uint8)
    out[:, :, 0:2] = d.astype(np.float16).view(np.uint8).reshape(rows, nsb, 2)
    out[:, :, 2:4] = dmin.astype(np.float16).view(np.uint8).reshape(rows, nsb, 2)
    out[:, :, 4:16] = sc.reshape(rows, nsb, 12)
    out[:, :, 16:] = qs.reshape(rows, nsb, 128)
    return out


def random_q8_0(rng: np.random.Generator, n: int, k: int):
    qs = rng.integers(-127, 128, size=(n, k), dtype=np.int8)
    d = (rng.standard_normal((n, k // Q8_BLOCK)) * 1e-2).astype(np.float16)
    return qs, d


def random_q4_k(rng: np.random.Generator, n: int, k: int):
    nsb = k // QK_K
    qs = rng.integers(0, 256, size=(n, nsb, 128), dtype=np.uint8)
    sc = rng.integers(0, 256, size=(n, nsb, 12), dtype=np.uint8)
    d = (rng.standard_normal((n, nsb)) * 1e-3).astype(np.float16)
    dmin = (rng.standard_normal((n, nsb)) * 1e-3).astype(np.float16)
    return qs, sc, d, dmin


def rel_err(y: np.ndarray, ref: np.ndarray) -> float:
    scale = float(np.max(np.abs(ref))) or 1.0
    return float(np.max(np.abs(y.astype(np.float64) - ref.astype(np.float64)))) / scale
