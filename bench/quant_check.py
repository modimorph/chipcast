#!/usr/bin/env python3
"""Correctness gate of the quantized GEMV bench (issue #41): for Q8_0, Q4_K and FP8, 3 shapes x 2 seeds against a dequantized FP32 reference (gguf-py when installed, else bench/quant_ref.py), plus a corrupted-scale negative control; one JSON on stdout, exit 0 only when every case passes and the control is caught."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import quant_gemv as Q
import quant_ref as R

SHAPES = [(256, 512), (1000, 1024), (4096, 4096)]
SEEDS = [1, 2]


def gguf_dequant(dtype: str, parts_np):
    try:
        from gguf.constants import GGMLQuantizationType as T
        from gguf.quants import dequantize
    except ImportError:
        return None, "quant_ref"
    rows = parts_np[0].shape[0]
    if dtype == "q8_0":
        blocks, t = R.q8_0_blocks(*parts_np), T.Q8_0
    else:
        blocks, t = R.q4_k_blocks(*parts_np), T.Q4_K
    return dequantize(blocks.reshape(rows, -1), t), "gguf-py"


def to_device(torch, dtype: str, parts_np):
    return tuple(torch.from_numpy(np.ascontiguousarray(p)).cuda() for p in parts_np)


def one(torch, dtype: str, n: int, k: int, seed: int, corrupt: bool = False):
    parts_np = Q.host_parts(dtype, n, k, seed)
    if corrupt:
        parts_np = tuple(p.copy() for p in parts_np)
        d = parts_np[1 if dtype == "q8_0" else 2]
        d[0] = (d[0].astype(np.float32) * 8 + 0.05).astype(np.float16)
    clean_np = Q.host_parts(dtype, n, k, seed)
    w, source = gguf_dequant(dtype, clean_np)
    if w is None:
        w = R.q8_0_dequant(*clean_np) if dtype == "q8_0" else R.q4_k_dequant(*clean_np)
    rng = np.random.default_rng(seed + 1000)
    x = torch.from_numpy(rng.standard_normal(k).astype(np.float32)).cuda().bfloat16()
    ref = w.astype(np.float64) @ x.float().cpu().numpy().astype(np.float64)
    y = torch.empty(n, device="cuda", dtype=torch.bfloat16)
    call = Q.q8_0_call if dtype == "q8_0" else Q.q4_k_call
    call(x, to_device(torch, dtype, parts_np), y)
    torch.cuda.synchronize()
    err = R.rel_err(y.float().cpu().numpy(), ref)
    return {"dtype": dtype, "n": n, "k": k, "seed": seed, "reference": source,
            "rel_err": err, "ok": bool(err <= Q.CHECK_TOL)}  # fmt: skip


def one_fp8(torch, n: int, k: int, seed: int):
    g = torch.Generator(device="cuda").manual_seed(seed)
    f8 = torch.float8_e4m3fn
    a8 = torch.randn(1, k, device="cuda", generator=g).to(f8)
    w8 = torch.randn(n, k, device="cuda", generator=g).to(f8)
    one_t = torch.tensor(1.0, device="cuda", dtype=torch.float32)
    r = torch._scaled_mm(a8, w8.t(), one_t, one_t, out_dtype=torch.bfloat16)
    y = r[0] if isinstance(r, tuple) else r
    torch.cuda.synchronize()
    ref = w8.float().cpu().numpy().astype(np.float64) @ a8[0].float().cpu().numpy()
    err = R.rel_err(y[0].float().cpu().numpy(), ref)
    return {"dtype": "fp8", "n": n, "k": k, "seed": seed, "reference": "fp32 upcast",
            "rel_err": err, "ok": bool(err <= Q.CHECK_TOL)}  # fmt: skip


def main() -> int:
    import torch

    cases = []
    for dtype in ("q8_0", "q4_k"):
        for n, k in SHAPES:
            for seed in SEEDS:
                cases.append(one(torch, dtype, n, k, seed))
    for n, k in SHAPES:
        for seed in SEEDS:
            try:
                cases.append(one_fp8(torch, n, k, seed))
            except Exception as e:  # noqa: BLE001
                cases.append({"dtype": "fp8", "n": n, "k": k, "seed": seed, "ok": False,
                              "error": f"{type(e).__name__}: {str(e)[:160]}"})  # fmt: skip
    controls = [one(torch, dt, 256, 512, 1, corrupt=True) for dt in ("q8_0", "q4_k")]
    caught = all(not c["ok"] for c in controls)
    by = {
        dt: all(c["ok"] for c in cases if c["dtype"] == dt)
        for dt in ("q8_0", "q4_k", "fp8")
    }
    out = {"schema": "chipcast.quant_check/v1", "tol": Q.CHECK_TOL, "pass_by_dtype": by,
           "negative_control_caught": caught, "cases": cases, "controls": controls,
           "torch": torch.__version__}  # fmt: skip
    print(json.dumps(out, sort_keys=True))
    return 0 if caught and all(by.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
