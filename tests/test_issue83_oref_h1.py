"""Issue #83: suite oref_h1, the offload referee's H1 grid (oref.wp10.h1.v1) as chipcast workloads; miss bytes equal the referee's own features and the bar can be met."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chipcast.oref_suite import oref_workloads
from chipcast.workloads import family, load_suite, offload_bytes

ROOT = Path(__file__).resolve().parents[1]
FEATS = ROOT / "research/oref/wp10-h1/features-v1.jsonl"
pytestmark = pytest.mark.skipif(
    not (ROOT / "research/oref/wp10-h1/manifest.json").is_file(),
    reason="research/oref/wp10-h1/manifest.json is withheld in this copy (docs/HISTORY.md)",
)


def test_suite_file_equals_the_generator():
    ws = oref_workloads("oref_h1")
    assert load_suite(ROOT / "suites" / "oref_h1.yaml") == ws and len(ws) == 88


def test_h1_has_at_least_five_families():
    fams = {family(w) for w in oref_workloads("oref_h1")}
    assert len(fams) >= 5


def test_moe_rows_split_the_referee_miss_bytes_by_cpu_share():
    feats = {json.loads(x)["row_id"]: json.loads(x) for x in FEATS.open()}
    moe = [w for w in oref_workloads("oref_h1") if w.kind == "moe_offload_decode"]
    assert len(moe) == 50
    for w in moe:
        b, f = offload_bytes(w), feats[w.params["oref_row"]]["breakdown"]
        miss = f["bytes_ram"] + f["bytes_cache_upload"]
        assert abs(b.ram_cpu + b.link - miss) <= max(1.0, 1e-9 * miss)
        if w.params["moe_cache_mib"]:
            share = w.params["cpu_share"]
            assert abs(b.ram_cpu - share * (b.ram_cpu + b.link)) <= 1.0
