"""Issue #41 WP8b: hybrid timing (events, then CUDA-graph replay for rows under a limit) and per-row method pairing. No torch."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_bench import ENV, _args

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common
import run_suite

from chipcast.noise_floor import compare_by_timing
from chipcast.schema import Measurement

_SPEC = importlib.util.spec_from_file_location("nf41h", ROOT / "scripts/noise_floor.py")
nf_script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(nf_script)
G = {"timing": "cuda_graph/v1", "graph_calls": 5}
EVENT_MS = {"short": 0.03, "edge": 0.18, "long": 2.0, "launch.graph": 0.01}


def _w(wid: str, mode: str | None = None) -> dict:
    params = {"family": wid} if mode is None else {"family": wid, "mode": mode}
    return {"workload_id": wid, "kind": "launch", "dtype": None, "params": params}


WS = [_w("short"), _w("edge"), _w("long"), _w("launch.graph", "graph")]


def _run(monkeypatch, capsys, ws, *, graph_fails=False, **over):
    calls = {"events": [], "graph": []}

    def events(b, w, i):
        calls["events"].append(b.wid)
        m = EVENT_MS[b.wid]
        return m, m * 0.9, m * 1.1

    def graph(b, w, i):
        calls["graph"].append(b.wid)
        if graph_fails:
            raise common.Skip("CUDA graph capture failed: x")
        return 0.01, 0.009, 0.011, 42

    monkeypatch.setattr(common, "time_cuda", events)
    monkeypatch.setattr(common, "time_graph", graph)
    monkeypatch.setattr(common, "profile_kernels", lambda b: [])
    monkeypatch.setattr(common, "capture_env", lambda: dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", dict)
    monkeypatch.setattr(
        run_suite,
        "builder_for",
        lambda w: lambda w2: type("B", (), {"wid": w2["workload_id"]})(),
    )
    monkeypatch.setattr(
        run_suite, "load_card_numbers", lambda p: {"bw_gb_s": 1.0, "bf16_tflops": 1.0}
    )
    rc = run_suite.run(_args(**over), ws)
    out = capsys.readouterr()
    rows = {r["workload_id"]: r for r in map(json.loads, out.out.splitlines())}
    notes = [
        json.loads(x[len("HYBRID ") :])
        for x in out.err.splitlines()
        if x.startswith("HYBRID ")
    ]
    return rc, rows, notes, calls


def test_hybrid_graphs_only_rows_under_the_limit(monkeypatch, capsys):
    rc, rows, notes, calls = _run(
        monkeypatch, capsys, WS, timing="hybrid", hybrid_max_ms=0.18
    )
    assert rc == 0
    assert calls["events"] == ["short", "edge", "long", "launch.graph"]
    assert calls["graph"] == ["short"]
    assert (rows["short"]["timing"], rows["short"]["graph_calls"]) == (
        "cuda_graph/v1",
        42,
    )
    assert rows["short"]["value"] == 0.01
    for wid in ("edge", "long", "launch.graph"):
        assert "timing" not in rows[wid] and "graph_calls" not in rows[wid]
        assert rows[wid]["value"] == EVENT_MS[wid]
        Measurement.model_validate(rows[wid])
    with pytest.raises(ValidationError, match="graph-timed line"):
        Measurement.model_validate(rows["short"])
    got = {n["workload_id"]: (n["method"], n["event_ms"]) for n in notes}
    assert got == {
        "short": ("graph", 0.03),
        "edge": ("events", 0.18),
        "long": ("events", 2.0),
        "launch.graph": ("events", 0.01),
    }


def test_hybrid_long_rows_equal_an_event_run(monkeypatch, capsys):
    _, hy, _, _ = _run(monkeypatch, capsys, WS, timing="hybrid", hybrid_max_ms=0.18)
    _, ev, notes, calls = _run(monkeypatch, capsys, WS, timing="events")
    assert notes == [] and calls["graph"] == []
    for wid in ("edge", "long"):
        drop = ("end_utc", "start_utc_self")
        assert {k: v for k, v in hy[wid].items() if k not in drop} == {
            k: v for k, v in ev[wid].items() if k not in drop
        }


def test_hybrid_keeps_the_event_value_when_capture_fails(monkeypatch, capsys):
    rc, rows, notes, _ = _run(
        monkeypatch,
        capsys,
        WS[:1],
        timing="hybrid",
        hybrid_max_ms=0.18,
        graph_fails=True,
    )
    assert rc == 0 and "timing" not in rows["short"]
    assert rows["short"]["value"] == 0.03
    assert notes[0]["method"] == "events" and "capture failed" in notes[0]["why"]


def test_cli_accepts_hybrid_and_a_limit():
    assert run_suite.main(["--dry-run", "--timing", "hybrid"]) == 0
    assert (
        run_suite.main(["--dry-run", "--timing", "hybrid", "--hybrid-max-ms", "0.1"])
        == 0
    )
    assert common.HYBRID_MAX_MS == 0.18


def test_compare_by_timing_pairs_only_rows_with_one_method():
    a = [
        {"workload_id": "x", "value": 1.0, **G},
        {"workload_id": "y", "value": 2.0},
        {"workload_id": "z", "value": 3.0, **G},
    ]
    b = [
        {"workload_id": "x", "value": 1.1, **G},
        {"workload_id": "y", "value": 2.0},
        {"workload_id": "z", "value": 3.0},
    ]
    res = compare_by_timing(a, b)
    assert res["method_mismatch"] == ["z"]
    assert set(res["by_method"]) == {"cuda_events/v1", "cuda_graph/v1"}
    assert res["by_method"]["cuda_graph/v1"]["n"] == 1
    assert res["by_method"]["cuda_events/v1"]["max_gap"] == 0.0


def _write(path: Path, rows: list[dict]) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(path)


def test_noise_floor_per_row_splits_methods_and_lists_mismatches(tmp_path, capsys):
    a = _write(
        tmp_path / "a.jsonl",
        [{"workload_id": "x", "value": 1.0, **G}, {"workload_id": "z", "value": 3.0}],
    )
    b = _write(
        tmp_path / "b.jsonl",
        [
            {"workload_id": "x", "value": 1.0, **G},
            {"workload_id": "z", "value": 3.0, **G},
        ],
    )
    assert nf_script.main(["--files", a, b]) == 2
    assert "mixed timing" in capsys.readouterr().err
    assert nf_script.main(["--files", a, b, "--per-row", "--json"]) == 0
    (res,) = json.loads(capsys.readouterr().out)
    assert res["n"] == 1 and res["method_mismatch"] == ["z"]
    assert "cuda_graph/v1, per row" in res["label"]
    assert nf_script.main(["--files", a, b, "--per-row"]) == 0
    assert "never compared: z" in capsys.readouterr().out
    assert nf_script.main(["--per-row"]) == 2
