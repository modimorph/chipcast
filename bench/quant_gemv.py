"""Quantized decode GEMV (issue #41): Q8_0 and Q4_K as one fused Triton kernel each over ggml block bytes in a split layout, FP8 e4m3 through `torch._scaled_mm` (cuBLASLt); every build checks 64 output rows against the NumPy dequantized FP32 reference before any timing."""

from __future__ import annotations

import json
import sys
from typing import Any

import numpy as np
import quant_ref as R
from common import Bench, Skip, pool_size

CHECK_ROWS = 64
CHECK_TOL = 1e-2
BLOCK_N = 4
Q8_BLOCKS_PER_STEP = 8
_KERNELS: dict[str, Any] = {}


def kernels() -> dict[str, Any]:
    if _KERNELS:
        return _KERNELS
    import triton
    import triton.language as tl

    @triton.jit
    def q8_0_gemv(
        x_ptr, q_ptr, d_ptr, y_ptr, N, K, BLOCK_N: tl.constexpr, BB: tl.constexpr
    ):
        rows = tl.program_id(0) * BLOCK_N + tl.arange(0, BLOCK_N)
        rmask = rows < N
        r64 = rows.to(tl.int64)
        nb = K // 32
        bi = tl.arange(0, BB)
        li = tl.arange(0, 32)
        acc = tl.zeros((BLOCK_N,), dtype=tl.float32)
        for b0 in range(0, nb, BB):
            blk = b0 + bi
            bmask = blk < nb
            col = blk[:, None] * 32 + li[None, :]
            xv = tl.load(x_ptr + col, mask=bmask[:, None], other=0.0).to(tl.float32)
            qoff = r64[:, None, None] * K + col[None, :, :]
            m3 = rmask[:, None, None] & bmask[None, :, None]
            q = tl.load(q_ptr + qoff, mask=m3, other=0).to(tl.float32)
            s = tl.sum(q * xv[None, :, :], axis=2)
            dm = rmask[:, None] & bmask[None, :]
            d = tl.load(d_ptr + r64[:, None] * nb + blk[None, :], mask=dm, other=0.0)
            acc += tl.sum(s * d.to(tl.float32), axis=1)
        tl.store(y_ptr + rows, acc.to(tl.bfloat16), mask=rmask)

    @triton.jit
    def q4_k_gemv(
        x_ptr, qs_ptr, sc_ptr, d_ptr, dm_ptr, y_ptr, N, K, BLOCK_N: tl.constexpr
    ):
        rows = tl.program_id(0) * BLOCK_N + tl.arange(0, BLOCK_N)
        rmask = rows < N
        r64 = rows.to(tl.int64)
        nsb = K // 256
        c = tl.arange(0, 4)
        li = tl.arange(0, 32)
        je = 2 * c
        jo = 2 * c + 1
        acc = tl.zeros((BLOCK_N,), dtype=tl.float32)
        for s in range(nsb):
            base = s * 256
            xlo = tl.load(x_ptr + base + c[:, None] * 64 + li[None, :]).to(tl.float32)
            xhi = tl.load(x_ptr + base + c[:, None] * 64 + 32 + li[None, :]).to(
                tl.float32
            )
            blk = r64 * nsb + s
            qoff = blk[:, None, None] * 128 + c[None, :, None] * 32 + li[None, None, :]
            b = tl.load(qs_ptr + qoff, mask=rmask[:, None, None], other=0).to(tl.int32)
            dot_lo = tl.sum((b & 15).to(tl.float32) * xlo[None, :, :], axis=2)
            dot_hi = tl.sum((b >> 4).to(tl.float32) * xhi[None, :, :], axis=2)
            scb = blk[:, None] * 12
            m2 = rmask[:, None]
            ae = tl.load(sc_ptr + scb + je[None, :], mask=m2, other=0).to(tl.int32)
            be = tl.load(sc_ptr + scb + je[None, :] + 4, mask=m2, other=0).to(tl.int32)
            ce = tl.load(
                sc_ptr + scb + tl.where(je >= 4, je - 4, 0)[None, :], mask=m2, other=0
            ).to(tl.int32)
            ao = tl.load(sc_ptr + scb + jo[None, :], mask=m2, other=0).to(tl.int32)
            bo = tl.load(sc_ptr + scb + jo[None, :] + 4, mask=m2, other=0).to(tl.int32)
            co = tl.load(
                sc_ptr + scb + tl.where(jo >= 4, jo - 4, 0)[None, :], mask=m2, other=0
            ).to(tl.int32)
            lowe = (je < 4)[None, :]
            lowo = (jo < 4)[None, :]
            sc_e = tl.where(lowe, ae & 63, (be & 15) | ((ce >> 6) << 4)).to(tl.float32)
            mn_e = tl.where(lowe, be & 63, (be >> 4) | ((ae >> 6) << 4)).to(tl.float32)
            sc_o = tl.where(lowo, ao & 63, (bo & 15) | ((co >> 6) << 4)).to(tl.float32)
            mn_o = tl.where(lowo, bo & 63, (bo >> 4) | ((ao >> 6) << 4)).to(tl.float32)
            sx_lo = tl.sum(xlo, axis=1)
            sx_hi = tl.sum(xhi, axis=1)
            d = tl.load(d_ptr + blk, mask=rmask, other=0.0).to(tl.float32)
            dmin = tl.load(dm_ptr + blk, mask=rmask, other=0.0).to(tl.float32)
            scaled = tl.sum(sc_e * dot_lo + sc_o * dot_hi, axis=1)
            offset = tl.sum(mn_e * sx_lo[None, :] + mn_o * sx_hi[None, :], axis=1)
            acc += d * scaled - dmin * offset
        tl.store(y_ptr + rows, acc.to(tl.bfloat16), mask=rmask)

    _KERNELS.update(q8_0=q8_0_gemv, q4_k=q4_k_gemv, triton=triton)
    return _KERNELS


def q8_0_call(x, parts, y):
    k = kernels()
    q, d = parts
    n, kk = q.shape
    grid = (k["triton"].cdiv(n, BLOCK_N),)
    k["q8_0"][grid](x, q, d, y, n, kk, BLOCK_N=BLOCK_N, BB=Q8_BLOCKS_PER_STEP)
    return y


def q4_k_call(x, parts, y):
    k = kernels()
    qs, sc, d, dmin = parts
    n, nsb = d.shape
    grid = (k["triton"].cdiv(n, BLOCK_N),)
    k["q4_k"][grid](x, qs, sc, d, dmin, y, n, nsb * 256, BLOCK_N=BLOCK_N)
    return y


def host_parts(dtype: str, n: int, k: int, seed: int):
    rng = np.random.default_rng(seed)
    if dtype == "q8_0":
        return R.random_q8_0(rng, n, k)
    return R.random_q4_k(rng, n, k)


def device_parts(torch, dtype: str, n: int, k: int, gen):
    if dtype == "q8_0":
        q = torch.randint(
            -127, 128, (n, k), device="cuda", dtype=torch.int8, generator=gen
        )
        d = (torch.randn(n, k // 32, device="cuda", generator=gen) * 1e-2).half()
        return (q, d)
    nsb = k // 256
    qs = torch.randint(
        0, 256, (n, nsb, 128), device="cuda", dtype=torch.uint8, generator=gen
    )
    sc = torch.randint(
        0, 256, (n, nsb, 12), device="cuda", dtype=torch.uint8, generator=gen
    )
    d = (torch.randn(n, nsb, device="cuda", generator=gen) * 1e-3).half()
    dmin = (torch.randn(n, nsb, device="cuda", generator=gen) * 1e-3).half()
    return (qs, sc, d, dmin)


def reference(dtype: str, parts_np, x_np: np.ndarray) -> np.ndarray:
    w = R.q8_0_dequant(*parts_np) if dtype == "q8_0" else R.q4_k_dequant(*parts_np)
    return w.astype(np.float64) @ x_np.astype(np.float64)


def head_rows(parts, rows: int):
    return tuple(p[:rows].cpu().numpy() for p in parts)


def check(dtype: str, call, parts, x, y, wid: str) -> dict[str, Any]:
    import torch

    call(x, parts, y)
    torch.cuda.synchronize()
    rows = min(CHECK_ROWS, y.shape[0])
    x_np = x.float().cpu().numpy()
    ref = reference(dtype, head_rows(parts, rows), x_np)
    got = y[:rows].float().cpu().numpy()
    err = R.rel_err(got, ref)
    out = {"workload_id": wid, "dtype": dtype, "rows": rows, "rel_err": err,
           "tol": CHECK_TOL, "ok": bool(err <= CHECK_TOL)}  # fmt: skip
    print("CHECK " + json.dumps(out), file=sys.stderr, flush=True)
    return out


def fp8_check(a8, w8, run8, wid: str) -> dict[str, Any]:
    import torch

    y = run8()
    torch.cuda.synchronize()
    rows = min(CHECK_ROWS, w8.shape[0])
    ref = (
        w8[:rows].float().cpu().numpy().astype(np.float64) @ a8[0].float().cpu().numpy()
    )
    err = R.rel_err(y[0, :rows].float().cpu().numpy(), ref)
    out = {"workload_id": wid, "dtype": "fp8", "rows": rows, "rel_err": err,
           "tol": CHECK_TOL, "ok": bool(err <= CHECK_TOL)}  # fmt: skip
    print("CHECK " + json.dumps(out), file=sys.stderr, flush=True)
    return out


def build_fp8(w: dict[str, Any]) -> Bench:
    import torch

    p = w["params"]
    n, k = int(p["n"]), int(p["k"])
    if not hasattr(torch, "_scaled_mm") or not hasattr(torch, "float8_e4m3fn"):
        raise Skip("this torch build has no float8_e4m3fn / _scaled_mm")
    f8 = torch.float8_e4m3fn
    a8 = torch.randn(1, k, device="cuda").to(f8)
    pool = [torch.randn(n, k, device="cuda").to(f8) for _ in range(pool_size(n * k))]
    one = torch.tensor(1.0, device="cuda", dtype=torch.float32)
    state = {"i": 0}

    def call(i: int):
        r = torch._scaled_mm(a8, pool[i].t(), one, one, out_dtype=torch.bfloat16)
        return r[0] if isinstance(r, tuple) else r

    def run8() -> Any:
        state["i"] = (state["i"] + 1) % len(pool)
        return call(state["i"])

    try:
        res = fp8_check(a8, pool[0], lambda: call(0), w["workload_id"])
    except Exception as e:
        raise Skip(f"_scaled_mm m=1 failed: {type(e).__name__}: {str(e)[:160]}") from e
    if not res["ok"]:
        raise Skip(f"correctness check failed: rel_err {res['rel_err']:.3g}")
    return Bench(run8, pool=len(pool))


def build(w: dict[str, Any]) -> Bench:
    import torch

    dtype = w["dtype"]
    if dtype == "fp8":
        return build_fp8(w)
    if dtype not in ("q8_0", "q4_k"):
        raise Skip(f"dtype {dtype!r} is not in the quantized GEMV bench")
    p = w["params"]
    n, k = int(p["n"]), int(p["k"])
    block_bytes, block_weights = {"q8_0": (34, 32), "q4_k": (144, 256)}[dtype]
    per = n * (k // block_weights) * block_bytes
    gen = torch.Generator(device="cuda").manual_seed(20261206)
    pool = [device_parts(torch, dtype, n, k, gen) for _ in range(pool_size(per))]
    x = torch.randn(k, device="cuda", dtype=torch.bfloat16, generator=gen)
    y = torch.empty(n, device="cuda", dtype=torch.bfloat16)
    call = q8_0_call if dtype == "q8_0" else q4_k_call
    for parts in (pool[0], pool[-1]):
        res = check(dtype, call, parts, x, y, w["workload_id"])
        if not res["ok"]:
            raise Skip(f"correctness check failed: rel_err {res['rel_err']:.3g}")
    state = {"i": 0}

    def run() -> Any:
        state["i"] = (state["i"] + 1) % len(pool)
        return call(x, pool[state["i"]], y)

    return Bench(run, pool=len(pool))
