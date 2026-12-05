#!/usr/bin/env python3
"""Graph-vs-eager output check (issue #41): K calls in one CUDA graph must give the eager outputs.

python bench/graph_check.py --suite suites/v0.yaml --seeds 1,2 --calls 8
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common
import run_suite

SHAPES = ("decode_gemv.1024x4096", "gemm_bf16.128x4096x4096", "attn_decode.b1.kv1024")


def outputs(w: dict[str, Any], seed: int, calls: int, graph: bool) -> list[Any]:
    import torch

    torch.manual_seed(seed)
    b = run_suite.builder_for(w)(w)
    if graph:
        g, outs = common.capture(b, calls, keep=True)
        g.replay()
    else:
        for _ in range(3):
            b.fn()
        outs = [b.fn().clone() for _ in range(calls)]
    torch.cuda.synchronize()
    return [o.float().cpu() for o in outs]


def check(w: dict[str, Any], seed: int, calls: int) -> dict[str, Any]:
    import torch

    eager = outputs(w, seed, calls, graph=False)
    graph = outputs(w, seed, calls, graph=True)
    diff = max(float((e - g).abs().max()) for e, g in zip(eager, graph))
    scale = max(float(e.abs().max()) for e in eager)
    return {
        "workload_id": w["workload_id"],
        "seed": seed,
        "calls": calls,
        "bitwise": all(torch.equal(e, g) for e, g in zip(eager, graph)),
        "max_abs_diff": diff,
        "max_abs_eager": scale,
        "distinct_calls": len({float(e.sum()) for e in eager}),
        "ok": diff <= 1e-2 * max(scale, 1e-30),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--suite", default="suites/v0.yaml")
    ap.add_argument("--shapes", default=",".join(SHAPES))
    ap.add_argument("--seeds", default="1,2")
    ap.add_argument("--calls", type=int, default=8)
    a = ap.parse_args(argv)
    want = a.shapes.split(",")
    ws = {w["workload_id"]: w for w in common.load_suite(Path(a.suite))}
    rows = [check(ws[i], int(s), a.calls) for i in want for s in a.seeds.split(",")]
    for r in rows:
        print(json.dumps(r, sort_keys=True), flush=True)
    return 0 if rows and all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
