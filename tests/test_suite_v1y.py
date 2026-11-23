"""Suite v1y file (issue #48, PR-B2): file pin, family counts, smoke key on the suite field."""

from __future__ import annotations

import hashlib
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import run_suite

from chipcast.workloads import family, load_suite, render_v1, v1_suites

SUITES, REGIME = v1_suites()
V1Y_FILE_SHA = "b5bc2a9552f9c19440836fa38be7fa32bfb607566440406efe4f05a1ef741c3e"
FAMILIES_PER_BLOCK = {"v1c": 3, "v1x": 39, "v1y": 33}
FAMILIES_PER_REGIME = {
    "v1x": {
        "attn_decode_4090_only": 9,
        "fp8": 8,
        "large_m": 8,
        "memory_bound": 1,
        "mid_m": 8,
        "small_m": 16,
        "unaligned_n": 5,
    },
    "v1y": {
        "fp8": 9,
        "large_m": 9,
        "memory_bound": 1,
        "mid_m": 9,
        "small_m": 18,
        "unaligned_n": 5,
    },
}


def test_v1y_file_equals_fresh_render_and_is_pinned():
    path = ROOT / "suites" / "v1y.yaml"
    raw = path.read_bytes()
    assert raw.decode() == render_v1("v1y", SUITES["v1y"])
    assert hashlib.sha256(raw).hexdigest() == V1Y_FILE_SHA
    got = load_suite(path)
    assert len(got) == 204
    assert [w.workload_id for w in got] == [w.workload_id for w in SUITES["v1y"]]


def test_family_counts_are_pinned_per_block_and_regime():
    for s, ws in SUITES.items():
        assert len({family(w) for w in ws}) == FAMILIES_PER_BLOCK[s]
    for s, want in FAMILIES_PER_REGIME.items():
        by: dict[str, set[str]] = defaultdict(set)
        for w in SUITES[s]:
            by[REGIME[w.workload_id]].add(family(w))
        assert {k: len(v) for k, v in by.items()} == want


def _row(wid, kind, dtype, suite, **params):
    return {
        "workload_id": wid,
        "suite": suite,
        "kind": kind,
        "dtype": dtype,
        "params": params,
    }


def test_smoke_ids_key_on_suite_not_on_id_prefix():
    # a future suite (v2 ids) gets its own largest copy and bf16 GEMM, not the v0 pair
    rows = [
        _row("v2.copy.small", "copy", None, "v2x", bytes=1 << 20),
        _row("v2.copy.big", "copy", None, "v2x", bytes=1 << 30),
        _row("v2.gemm.small", "gemm", "bf16", "v2x", m=64, n=64, k=64),
        _row("v2.gemm.big", "gemm", "bf16", "v2x", m=4096, n=4096, k=4096),
    ]
    assert run_suite.smoke_ids(rows) == ("v2.copy.big", "v2.gemm.big")
    # a row with no `suite` field counts as v0
    bare = [{k: v for k, v in r.items() if k != "suite"} for r in rows]
    assert run_suite.smoke_ids(bare) == (run_suite.SMOKE_COPY, run_suite.SMOKE_GEMM)


def test_smoke_ids_v0_unchanged_for_full_subset_and_empty():
    v0 = [w.dump() for w in load_suite(ROOT / "suites" / "v0.yaml")]
    fixed = (run_suite.SMOKE_COPY, run_suite.SMOKE_GEMM)
    assert run_suite.smoke_ids(v0) == fixed
    assert (
        run_suite.smoke_ids([w for w in v0 if w["workload_id"] not in fixed][:5])
        == fixed
    )
    assert run_suite.smoke_ids([]) == fixed
    # the loaded v0 yaml rows (as the runner reads them) say suite v0
    assert {w["suite"] for w in v0} == {"v0"}
