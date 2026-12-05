"""Issue #83: suite oref_blind, the offload referee's blind grid (oref.w3.blind_grid.v1) as chipcast workloads; miss bytes equal the referee's own features."""

from __future__ import annotations

import json
from pathlib import Path

from chipcast.oref_suite import oref_workloads
from chipcast.workloads import load_suite, offload_bytes

ROOT = Path(__file__).resolve().parents[1]
FEATS = ROOT / "research/oref/w3-blind-grid/features-v1.jsonl"


def test_suite_file_equals_the_generator():
    ws = oref_workloads("oref_blind")
    assert load_suite(ROOT / "suites" / "oref_blind.yaml") == ws and len(ws) == 66


def test_moe_rows_split_the_referee_miss_bytes_by_cpu_share():
    feats = {json.loads(x)["row_id"]: json.loads(x) for x in FEATS.open()}
    moe = [w for w in oref_workloads("oref_blind") if w.kind == "moe_offload_decode"]
    assert len(moe) == 36
    for w in moe:
        b, f = offload_bytes(w), feats[w.params["oref_row"]]["breakdown"]
        miss = f["bytes_ram"] + f["bytes_cache_upload"]
        assert abs(b.ram_cpu + b.link - miss) <= max(1.0, 1e-9 * miss)
        if w.params["moe_cache_mib"]:
            share = w.params["cpu_share"]
            assert abs(b.ram_cpu - share * (b.ram_cpu + b.link)) <= 1.0
