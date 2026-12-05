"""Control-subset drift of a bench session (issue #62 step 2): start-vs-end gap of fixed rows.

The noise floor is the median control gap over between-session pairs; drift over it flags.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from itertools import combinations
from typing import Any

from chipcast.noise_floor import compare, timing_by_workload, values_by_workload
from chipcast.score import median

V0_RTX4090_CONTROL = (
    "attn_decode.b8.kv32768",
    "copy.1GiB",
    "decode_gemv.151936x4096",
    "gemm_bf16.128x151936x4096",
    "gemm_bf16.16x151936x4096",
    "gemm_bf16.2048x12288x4096",
    "gemm_bf16.2048x151936x4096",
    "gemm_bf16.2048x4096x12288",
    "gemm_bf16.8192x8192x8192",
    "gemm_fp8.2048x151936x4096",
    "gemm_fp8.8192x8192x8192",
)


def _control_rows(rows: Iterable[Any], keep: set[str]) -> list[dict[str, Any]]:
    return [r for r in rows if isinstance(r, dict) and r.get("workload_id") in keep]


def control_gap(
    start: Iterable[Any],
    end: Iterable[Any],
    control: Sequence[str] = V0_RTX4090_CONTROL,
    s_start: str = "start",
    s_end: str = "end",
) -> dict[str, Any]:
    keep = set(control)
    ra, rb = _control_rows(start, keep), _control_rows(end, keep)
    va, vb = values_by_workload(ra, s_start), values_by_workload(rb, s_end)
    ta, tb = timing_by_workload(ra), timing_by_workload(rb)
    both = sorted(set(va) & set(vb))
    mismatch = [i for i in both if ta[i] != tb[i]]
    same = [i for i in both if ta[i] == tb[i]]
    if not same:
        raise ValueError(f"{s_start} and {s_end} share no control row on one method")
    res = compare({i: va[i] for i in same}, {i: vb[i] for i in same})
    return {
        **res,
        "control": list(control),
        "method_mismatch": mismatch,
        "missing": sorted(keep - set(both)),
    }


def noise_floor(
    sessions: Mapping[str, Iterable[Any]],
    control: Sequence[str] = V0_RTX4090_CONTROL,
) -> dict[str, Any]:
    runs = {k: list(v) for k, v in sessions.items()}
    if len(runs) < 2:
        raise ValueError("a noise floor needs runs of at least two sessions")
    pairs = {
        f"{x} vs {y}": control_gap(runs[x], runs[y], control, x, y)["median_gap"]
        for x, y in combinations(sorted(runs), 2)
    }
    vals = sorted(pairs.values())
    return {
        "floor": median(vals),
        "n_sessions": len(runs),
        "n_pairs": len(vals),
        "pair_min": vals[0],
        "pair_max": vals[-1],
        "pairs": pairs,
    }


def drifted(drift: float, floor: float) -> bool:
    return drift > floor
