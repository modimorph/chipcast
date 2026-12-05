"""Issue #41 part 2: one timing method per compared pair, suite g1 (launch.graph) and the graph check script. No torch."""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest

from chipcast.noise_floor import same_timing, timing_of
from chipcast.workloads import g1_workloads, load_suite, render_v1

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("nf41", ROOT / "scripts/noise_floor.py")
nf_script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(nf_script)
G = {"timing": "cuda_graph/v1", "graph_calls": 5}


def test_timing_of_reads_absent_as_events_and_refuses_a_mixed_run():
    assert timing_of([{"value": 1}, {"timing": None}]) == "cuda_events/v1"
    assert timing_of([]) == "cuda_events/v1"
    assert timing_of([dict(G)]) == "cuda_graph/v1"
    with pytest.raises(ValueError, match="mixed timing"):
        timing_of([dict(G), {}], "r")
    with pytest.raises(ValueError, match="never compared"):
        same_timing([{}], [dict(G)])


def _write(path: Path, rows: list[dict]) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(path)


def test_noise_floor_files_compares_one_method_and_refuses_two(tmp_path, capsys):
    a = _write(tmp_path / "a.jsonl", [{"workload_id": "x", "value": 1.0, **G}])
    b = _write(tmp_path / "b.jsonl", [{"workload_id": "x", "value": 1.05, **G}])
    e = _write(tmp_path / "e.jsonl", [{"workload_id": "x", "value": 1.0}])
    assert nf_script.main(["--files", a, b, "--json"]) == 0
    (res,) = json.loads(capsys.readouterr().out)
    assert res["n"] == 1 and math.isclose(res["median_gap"], 0.05 / 1.025)
    assert "cuda_graph/v1" in res["label"]
    assert nf_script.main(["--files", a, e]) == 2
    assert "never compared" in capsys.readouterr().err
    assert nf_script.main(["--files", a, str(tmp_path / "missing.jsonl")]) == 2


def test_suite_g1_file_is_generated_and_holds_launch_graph():
    ws = g1_workloads()
    assert (ROOT / "suites/g1.yaml").read_text() == render_v1("g1", ws)
    (w,) = load_suite(ROOT / "suites/g1.yaml")
    got = (w.workload_id, w.suite, w.kind, w.params["mode"], w.params["family"])
    assert got == ("launch.graph", "g1", "launch", "graph", "launch.graph")


def test_graph_check_names_three_v0_shapes_and_imports_without_torch():
    sys.path.insert(0, str(ROOT / "bench"))
    import graph_check

    ids = {w.workload_id for w in load_suite(ROOT / "suites/v0.yaml")}
    assert set(graph_check.SHAPES) <= ids and len(graph_check.SHAPES) == 3
