"""Decode GEMV: `y[1,N] = x[1,K] @ W^T` with W of shape (N, K), bf16 (weight streaming).

W rotates over a pool of copies (at least 512 MiB in total) so every call reads cold weights
from HBM, as a decode step does.
"""

from __future__ import annotations

from typing import Any

from common import Bench, pool_size


def build(w: dict[str, Any]) -> Bench:
    import torch
    import torch.nn.functional as F

    p = w["params"]
    n, k = int(p["n"]), int(p["k"])
    x = torch.randn(1, k, device="cuda", dtype=torch.bfloat16)
    pool = [
        torch.randn(n, k, device="cuda", dtype=torch.bfloat16)
        for _ in range(pool_size(n * k * 2))
    ]
    state = {"i": 0}

    def run() -> Any:
        state["i"] = (state["i"] + 1) % len(pool)
        return F.linear(x, pool[state["i"]])

    return Bench(run, pool=len(pool))
