"""GEMM `C[M,N] = A[M,K] @ B[K,N]`, bf16 (torch.mm) and fp8 e4m3 (torch._scaled_mm).

B rotates over a pool of copies (at least 512 MiB in total) so a small weight matrix does not
stay in L2 across iterations. The same pool rule applies on every chip.
A build that cannot run fp8 raises `Skip`: the record is skipped, never faked.
"""

from __future__ import annotations

from typing import Any

from common import Bench, Skip, pool_size


def build(w: dict[str, Any]) -> Bench:
    import torch

    p = w["params"]
    m, n, k = int(p["m"]), int(p["n"]), int(p["k"])
    if w["dtype"] == "bf16":
        a = torch.randn(m, k, device="cuda", dtype=torch.bfloat16)
        pool = [
            torch.randn(k, n, device="cuda", dtype=torch.bfloat16)
            for _ in range(pool_size(k * n * 2))
        ]
        out = torch.empty(m, n, device="cuda", dtype=torch.bfloat16)
        state = {"i": 0}

        def run() -> Any:
            state["i"] = (state["i"] + 1) % len(pool)
            return torch.mm(a, pool[state["i"]], out=out)

        return Bench(run, pool=len(pool))
    if w["dtype"] == "fp8":
        if not hasattr(torch, "_scaled_mm") or not hasattr(torch, "float8_e4m3fn"):
            raise Skip("this torch build has no float8_e4m3fn / _scaled_mm")
        if m % 16 or n % 16 or k % 16:
            raise Skip("_scaled_mm needs dimensions divisible by 16")
        f8 = torch.float8_e4m3fn
        a8 = torch.randn(m, k, device="cuda").to(f8)
        # B must be column-major: store (N, K) row-major and pass its transpose.
        pool = [
            torch.randn(n, k, device="cuda").to(f8) for _ in range(pool_size(n * k))
        ]
        one = torch.tensor(1.0, device="cuda", dtype=torch.float32)
        state = {"i": 0}

        def run8() -> Any:
            state["i"] = (state["i"] + 1) % len(pool)
            r = torch._scaled_mm(
                a8, pool[state["i"]].t(), one, one, out_dtype=torch.bfloat16
            )
            return r[0] if isinstance(r, tuple) else r

        try:
            run8()
            torch.cuda.synchronize()
        except Exception as e:
            raise Skip(f"_scaled_mm failed: {type(e).__name__}: {str(e)[:120]}") from e
        return Bench(run8, pool=len(pool))
    raise Skip(f"dtype {w['dtype']!r} is not in the bench")
