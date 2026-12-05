"""Attention decode: one query token, GQA (32 query heads, 8 KV heads, head_dim 128).

Uses `torch.nn.functional.scaled_dot_product_attention(..., enable_gqa=True)`. K and V rotate
over a pool of caches (at least 512 MiB in total). The backend torch picks is not stored in the
measurement; it shows in the traced kernel names (`kernels[].name`). A torch without
`enable_gqa` raises `Skip` (repeating K and V would add a copy cost that no other chip pays).
"""

from __future__ import annotations

from typing import Any

from common import Bench, Skip, pool_size


def build(w: dict[str, Any]) -> Bench:
    import torch
    import torch.nn.functional as F

    p = w["params"]
    b, length = int(p["batch"]), int(p["kv_len"])
    hq, hkv, d = int(p["heads_q"]), int(p["heads_kv"]), int(p["head_dim"])
    q = torch.randn(b, hq, 1, d, device="cuda", dtype=torch.bfloat16)
    per = 2 * b * hkv * length * d * 2
    pool = [
        (
            torch.randn(b, hkv, length, d, device="cuda", dtype=torch.bfloat16),
            torch.randn(b, hkv, length, d, device="cuda", dtype=torch.bfloat16),
        )
        for _ in range(pool_size(per))
    ]
    state = {"i": 0}

    def run() -> Any:
        state["i"] = (state["i"] + 1) % len(pool)
        k, v = pool[state["i"]]
        return F.scaled_dot_product_attention(q, k, v, enable_gqa=True)

    try:
        run()
        torch.cuda.synchronize()
    except TypeError as e:
        raise Skip(f"scaled_dot_product_attention has no enable_gqa: {e}") from e
    return Bench(run, pool=len(pool))
