"""Suite v1 files (issue #48, PR-B1): file pins, run order, unaligned rule, v0 smoke gate."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import run_suite

from chipcast.workloads import family, load_suite, render_v1, v1_suites

SUITES, _ = v1_suites()
FILE_SHA = {
    "v1c": "055418fff51065785d0b885fa10d0c27f65c2b0c917bc63890dd1bce39e9737f",
    "v1x": "9e142b27e3de7e0b1f29ff1542e443c0896087a51bb1e42887a23553ad8a272d",
}
# sha256 of the ids joined by newline in RUN ORDER (the file pins cover v1c and v1x; v1y has no file yet)
ORDER_SHA = {
    "v1c": "fd3c85a82784310c5ce7197c3f2238b9046e0711d8048f0caf65774cad039b2e",
    "v1x": "723c2ffcab574541a9612aa5318736be2a8f4f7c01e708c01eb03da3457519e9",
    "v1y": "619f81acd9d059d7a8c0f0b4b144a268c825f23e0ccc528dce2f692f33bb5e0d",
}


def test_files_equal_fresh_render_and_are_pinned():
    for s, sha in FILE_SHA.items():
        raw = (ROOT / "suites" / f"{s}.yaml").read_bytes()
        assert raw.decode() == render_v1(s, SUITES[s])
        assert hashlib.sha256(raw).hexdigest() == sha
        got = load_suite(ROOT / "suites" / f"{s}.yaml")
        assert [w.workload_id for w in got] == [w.workload_id for w in SUITES[s]]


def test_run_order_is_pinned():
    for s, sha in ORDER_SHA.items():
        ids = "\n".join(w.workload_id for w in SUITES[s])
        assert hashlib.sha256(ids.encode()).hexdigest() == sha


def test_unaligned_rule_and_aligned_twin():
    for s in ("v1x", "v1y"):
        rows = SUITES[s]
        have = {
            (w.dtype, w.params.get("m"), w.params.get("n"), w.params.get("k"))
            for w in rows
        }
        un = [w for w in rows if family(w).endswith(".unaligned")]
        assert len(un) == 15
        for w in un:
            p = w.params
            assert p["n"] % 8 == 0 and p["n"] % 64 != 0, w.workload_id
            assert ("bf16", p["m"], p["n"] + 40, p["k"]) in have, w.workload_id


def test_v0_smoke_ids_unchanged_for_any_only_subset():
    v0 = load_suite(ROOT / "suites" / "v0.yaml")
    fixed = (run_suite.SMOKE_COPY, run_suite.SMOKE_GEMM)
    assert run_suite.smoke_ids([w.dump() for w in v0]) == fixed
    sub = [w.dump() for w in v0 if w.workload_id not in fixed][:5]
    assert run_suite.smoke_ids(sub) == fixed
    assert run_suite.smoke_ids([]) == fixed
