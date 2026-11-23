"""Suite v1 generator (issue #48, part 1): counts, pairs, disjointness from v0, determinism.

No GPU, no ledger read. The v0 side is read from the committed `suites/v0.yaml`.
"""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import run_suite

from chipcast.workloads import (
    GIB,
    V1_ATTN_KV_CAP,
    V1_PAIRS,
    Analytic,
    analytic,
    load_suite,
    render_v1,
    v0_workloads,
    v1_suites,
)

SUITES, REGIME = v1_suites()
ALL = [w for ws in SUITES.values() for w in ws]
V0 = load_suite(ROOT / "suites" / "v0.yaml")


def _nk(ws):
    return {(w.params["n"], w.params["k"]) for w in ws if "n" in w.params}


def _key(w):
    p = w.params
    if w.kind in ("gemm", "gemv"):
        return ("mm", w.dtype, p["m"], p["n"], p["k"])
    if w.kind == "copy":
        return ("copy", p["bytes"])
    if w.kind == "launch":
        return ("launch",)
    return ("attn", p["batch"], p["kv_len"], p["heads_q"], p["heads_kv"], p["head_dim"])


def _sha(ws):
    return hashlib.sha256(
        "\n".join(sorted(w.workload_id for w in ws)).encode()
    ).hexdigest()


def test_row_counts():
    assert {k: len(v) for k, v in SUITES.items()} == {"v1c": 7, "v1x": 219, "v1y": 204}
    assert all(w.suite == s for s, ws in SUITES.items() for w in ws)


def test_regime_counts():
    def per(suite):
        return Counter(REGIME[w.workload_id] for w in SUITES[suite])

    for suite, n in (("v1x", 40), ("v1y", 45)):
        c = per(suite)
        assert [c[r] for r in ("small_m", "mid_m", "large_m", "fp8")] == [n] * 4
        assert c["unaligned_n"] == 15
    assert per("v1x")["memory_bound"] == 8 and per("v1y")["memory_bound"] == 9
    assert per("v1x")["attn_decode_4090_only"] == 36
    assert "attn_decode" not in {w.kind for w in SUITES["v1y"]}
    assert per("v1c") == Counter(calibration=7)


def test_seventeen_pairs_split_without_overlap():
    assert len(V1_PAIRS) == len({(n, k) for n, k, _ in V1_PAIRS}) == 17
    x, y = _nk(SUITES["v1x"]), _nk(SUITES["v1y"])
    assert not x & y
    # the unaligned rows use N - 40; the 17 aligned pairs are what the split divides
    aligned = {(n, k) for n, k, _ in V1_PAIRS}
    assert len((x | y) & aligned) == 17
    assert len(x & aligned) == 8 and len(y & aligned) == 9


def test_no_overlap_with_v0():
    v0_ids = {w.workload_id for w in V0}
    assert v0_ids == {w.workload_id for w in v0_workloads()}
    assert len(v0_ids) == 56
    assert not {w.workload_id for w in ALL} & v0_ids
    assert all(w.workload_id.startswith("v1.") for w in ALL)
    assert not {_key(w) for w in ALL} & {_key(w) for w in V0}
    assert not _nk(ALL) & _nk(V0)
    for w in ALL:
        if "n" in w.params:
            for a, b in _nk(V0):
                assert not (
                    abs(a - w.params["n"]) <= 64 and abs(b - w.params["k"]) <= 64
                ), w.workload_id


def test_ids_unique_and_attention_cap():
    ids = [w.workload_id for w in ALL]
    assert len(ids) == len(set(ids)) == 430
    for w in ALL:
        if w.kind == "attn_decode":
            p = w.params
            kv = 2 * p["batch"] * p["heads_kv"] * p["kv_len"] * p["head_dim"] * 2
            assert kv <= V1_ATTN_KV_CAP == 4 * GIB


def test_deterministic():
    again, regime2 = v1_suites()
    assert regime2 == REGIME
    for s in SUITES:
        assert [w.workload_id for w in again[s]] == [w.workload_id for w in SUITES[s]]
        assert render_v1(s, again[s]) == render_v1(s, SUITES[s])


def test_run_order_is_shuffled():
    for s in ("v1x", "v1y"):
        ids = [w.workload_id for w in SUITES[s]]
        assert ids != sorted(ids)


def test_id_list_hashes_pinned():
    assert (
        _sha(SUITES["v1c"])
        == "d4028671f3991bb547aab522e35975d37cb26d3d13923febdd758b1a9f548966"
    )
    assert (
        _sha(SUITES["v1x"])
        == "54374b69dfac842f290219ec7691a437a342c071beb685603bbb24daba83ee89"
    )
    assert (
        _sha(SUITES["v1y"])
        == "a4fead4f24ca756c946652bb3ae1f2c8c770ca338c96c697b55fce6aef40ed85"
    )


def test_render_round_trips_and_is_compact(tmp_path):
    for s, ws in SUITES.items():
        text = render_v1(s, ws)
        assert (
            text.count("\n") == len(ws) + 3
        )  # three header lines, one line per workload
        path = tmp_path / f"{s}.yaml"
        path.write_text(text, encoding="utf-8")
        assert [w.dump() for w in load_suite(path)] == [w.dump() for w in ws]
        assert yaml.safe_load(text)["suite"] == s


def test_analytic_hand_computed():
    by_id = {w.workload_id: w for w in ALL}
    # gemm bf16 m=2048 n=5120 k=5120: 2mnk flops; (mk + kn) * 2 + mn * 2 bytes
    g = analytic(by_id["v1.gemm_bf16.2048x5120x5120"])
    assert g == Analytic(
        2.0 * 2048 * 5120 * 5120,
        float((2048 * 5120 + 5120 * 5120) * 2 + 2048 * 5120 * 2),
    )
    # copy 768 MiB: read plus write
    assert analytic(by_id["v1.copy.768MiB"]) == Analytic(0.0, 2.0 * 768 * 1024 * 1024)
    # attention hq40 hkv8 b2 kv512 d128
    a = analytic(by_id["v1.attn_decode.hq40kv8.b2.kv512"])
    assert a.flops == 4.0 * 2 * 40 * 512 * 128
    assert a.bytes == 2.0 * 2 * 8 * 512 * 128 * 2 + 2.0 * 2 * 40 * 128 * 2


def test_smoke_ids_per_suite():
    v0 = [w.dump() for w in V0]
    assert run_suite.smoke_ids(v0) == (run_suite.SMOKE_COPY, run_suite.SMOKE_GEMM)
    dumped = {s: [w.dump() for w in ws] for s, ws in SUITES.items()}
    for ws in dumped.values():
        copy_id, gemm_id = run_suite.smoke_ids(ws)
        ids = {w["workload_id"] for w in ws}
        assert copy_id in ids and gemm_id in ids
        assert (
            copy_id not in (run_suite.SMOKE_COPY,) and gemm_id != run_suite.SMOKE_GEMM
        )
    assert run_suite.smoke_ids(dumped["v1y"])[0] == "v1.copy.768MiB"
    assert run_suite.smoke_ids(dumped["v1c"]) == (
        "v1.copy.3072MiB",
        "v1.gemm_bf16.16384x16384x16384",
    )
