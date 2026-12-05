"""Run-to-run gap `|a-b| / mean(a,b)` of two runs of one suite (issue #62). Pure functions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from math import isfinite
from typing import Any

from chipcast.score import median, quantile
from chipcast.workloads import family, v0_workloads

OVER = 0.10  # a workload gap above this is listed
EVENTS = "cuda_events/v1"


def _usable(v: float) -> bool:
    return isfinite(v) and v > 0


def signed_gap(a: float, b: float) -> float:
    """`(a-b) / mean(a,b)`. Both values must be finite and positive."""
    if not (_usable(a) and _usable(b)):
        raise ValueError(f"values must be positive, got {a!r} and {b!r}")
    if isfinite(a + b):  # exact subtraction first: scaling first loses a bit near 0.10
        return 2.0 * (a - b) / (a + b)
    x, y = a / max(a, b), b / max(a, b)  # a + b overflows: scale into (0, 1]
    return 2.0 * (x - y) / (x + y)


def rel_gap(a: float, b: float) -> float:
    return abs(signed_gap(a, b))


def _short(raw: Any) -> str:
    """`str(raw)[:40]` that cannot raise (`str` of an int over 4300 digits does)."""
    try:
        return str(raw)[:40]
    except ValueError:
        return f"<{type(raw).__name__}, too long to print>"


def _utf8(s: str) -> bool:
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate would crash the table print
        return False
    return True


BLANK = object()  # stands for a blank file line, so row numbers stay physical


def values_by_workload(lines: Iterable[Any], source: str = "run") -> dict[str, float]:
    """`{id: value}`. Any bad field raises `ValueError` naming `source` and the 1-based row
    (= physical line when blank lines are `BLANK`)."""
    out: dict[str, float] = {}
    for i, r in enumerate(lines, 1):
        if r is BLANK:
            continue
        r = r if isinstance(r, dict) else {}  # a non-object row fails the id check
        wid, raw = r.get("workload_id"), r.get("value")
        try:
            v = 0.0 if isinstance(raw, bool) or raw is None else float(raw)
            why = (
                "workload_id must be a non-empty string"
                if not isinstance(wid, str) or not wid
                else "workload_id must encode as UTF-8"
                if not _utf8(wid)
                else "value must be a finite positive number"
                if not _usable(v)
                else "workload_id appears twice"
                if wid in out
                else ""
            )
        except (TypeError, ValueError, OverflowError) as e:
            why = f"value is not a number ({e})"
        if why:
            raise ValueError(f"{source} row {i}: {why}; got {wid!r}, {_short(raw)!r}")
        out[wid] = v
    return out


def timing_of(lines: Iterable[Any], source: str = "run") -> str:
    seen = {str(r.get("timing") or EVENTS) for r in lines if isinstance(r, dict)} or {
        EVENTS
    }
    if len(seen) > 1:
        raise ValueError(f"{source}: mixed timing methods {sorted(seen)}")
    return seen.pop()


def same_timing(a: list[Any], b: list[Any], sa: str = "a", sb: str = "b") -> str:
    ta, tb = timing_of(a, sa), timing_of(b, sb)
    if ta != tb:
        raise ValueError(f"{sa} is {ta} and {sb} is {tb}: never compared")
    return ta


def timing_by_workload(lines: Iterable[Any]) -> dict[str, str]:
    return {
        str(r.get("workload_id")): str(r.get("timing") or EVENTS)
        for r in lines
        if isinstance(r, dict)
    }


def compare_by_timing(
    ra: list[Any], rb: list[Any], sa: str = "a", sb: str = "b"
) -> dict[str, Any]:
    """Per-row method pairing for hybrid runs: each workload is compared only when both runs
    timed it with the same method; rows timed differently are listed in `method_mismatch`."""
    va, vb = values_by_workload(ra, sa), values_by_workload(rb, sb)
    ta, tb = timing_by_workload(ra), timing_by_workload(rb)
    both = sorted(set(va) & set(vb))
    mismatch = [i for i in both if ta[i] != tb[i]]
    by_method: dict[str, Any] = {}
    for m in sorted({ta[i] for i in both if i not in mismatch}):
        ids = [i for i in both if ta[i] == tb[i] == m]
        by_method[m] = compare({i: va[i] for i in ids}, {i: vb[i] for i in ids})
    return {"by_method": by_method, "method_mismatch": mismatch}


def compare(
    a: dict[str, float],
    b: dict[str, float],
    families: dict[str, str] | None = None,
    *,
    over: float = OVER,
) -> dict[str, Any]:
    """Per-workload gap of two runs. Only workloads in both runs with finite positive values
    count; unpaired ids are counted (`only_a`, `only_b`), unusable ones listed (`excluded`)."""
    fam = (
        families
        if families is not None
        else {w.workload_id: family(w) for w in v0_workloads()}
    )
    both = sorted(set(a) & set(b))
    ids = [i for i in both if _usable(a[i]) and _usable(b[i])]
    if not ids:
        raise ValueError("the two runs share no usable workload")
    rows = [
        {
            "workload_id": i,
            "family": fam.get(i, "?"),
            "a": a[i],
            "b": b[i],
            "gap": rel_gap(a[i], b[i]),
            "signed": signed_gap(a[i], b[i]),
        }
        for i in ids
    ]
    gaps = sorted(r["gap"] for r in rows)
    by_fam: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_fam[r["family"]].append(r["gap"])
    return {
        "n": len(rows),
        "n_families": len(by_fam),
        "only_a": len(set(a) - set(b)),
        "only_b": len(set(b) - set(a)),
        "excluded": [i for i in both if i not in ids],
        "median_gap": median(gaps),
        "p90_gap": quantile(gaps, 0.90),
        "max_gap": gaps[-1],
        "median_signed": median([r["signed"] for r in rows]),
        "family_median_gaps": {k: median(v) for k, v in sorted(by_fam.items())},
        "over_threshold": over,
        "over": [r for r in sorted(rows, key=lambda r: -r["gap"]) if r["gap"] > over],
    }
