"""Issue #41 part 1: CUDA-graph replay timing (cuda_graph/v1) in the bench and the schema guard. No torch."""

from __future__ import annotations

import contextlib
import json
import math
import sys
import types
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common
import run_suite
from test_bench import ENV, _args

from chipcast.contract import _rule_field
from chipcast.schema import Measurement

LAUNCH_GRAPH = {
    "workload_id": "launch.graph",
    "kind": "launch",
    "dtype": None,
    "params": {"family": "launch.graph", "mode": "graph"},
}


class FakeCuda:
    def __init__(self) -> None:
        self.now = 0.0
        self.graph: FakeGraph | None = None
        self.captures: list[int] = []

    def run(self, eager_ms: float, graph_ms: float) -> object:
        if self.graph is not None:
            self.graph.cost += graph_ms
            self.graph.nodes += 1
        else:
            self.now += eager_ms
        return types.SimpleNamespace(clone=lambda: "copy")


class FakeGraph:
    def __init__(self) -> None:
        self.cost = 0.0
        self.nodes = 0

    def replay(self) -> None:
        CLOCK.now += self.cost


CLOCK = FakeCuda()


class FakeEvent:
    def __init__(self, enable_timing: bool = False) -> None:
        self.t = 0.0

    def record(self) -> None:
        self.t = CLOCK.now

    def elapsed_time(self, end: FakeEvent) -> float:
        return end.t - self.t


class FakeStream:
    def wait_stream(self, other: object) -> None:
        pass


@contextlib.contextmanager
def _graph(g: FakeGraph):
    CLOCK.graph = g
    yield
    CLOCK.graph = None
    CLOCK.captures.append(g.nodes)


def fake_torch() -> types.ModuleType:
    t = types.ModuleType("torch")
    t.cuda = types.SimpleNamespace(
        Event=FakeEvent,
        Stream=FakeStream,
        CUDAGraph=FakeGraph,
        synchronize=lambda: None,
        current_stream=FakeStream,
        stream=lambda s: contextlib.nullcontext(),
        graph=_graph,
    )
    return t


@pytest.fixture
def torch(monkeypatch):
    global CLOCK
    CLOCK = FakeCuda()
    monkeypatch.setitem(sys.modules, "torch", fake_torch())
    return CLOCK


def test_graph_calls_reach_the_target_and_cover_the_pool():
    top = common.GRAPH_MAX_CALLS
    cases = [(0.02, 1, 50), (0.02, 64, 64), (2.5, 1, 1), (2.5, 32, 32), (0.0, 1, top)]
    assert [common.graph_calls(c, p) for c, p, _ in cases] == [w for *_, w in cases]
    assert common.graph_calls(1e-7) == top


def test_time_graph_recalibrates_k_from_the_replay_and_divides_by_k(torch):
    b = common.Bench(lambda: torch.run(eager_ms=0.02, graph_ms=0.01))
    med, q25, q75, k = common.time_graph(b, warmup=2, iters=7)
    assert k == 100
    assert torch.captures == [50, 100]
    assert (
        math.isclose(med, 0.01) and math.isclose(q25, 0.01) and math.isclose(q75, 0.01)
    )


def test_time_graph_divides_by_the_divisor_and_keeps_k_when_one_replay_is_long(torch):
    b = common.Bench(lambda: torch.run(eager_ms=3.0, graph_ms=2.0), divisor=4, pool=3)
    med, _, _, k = common.time_graph(b, warmup=1, iters=5)
    assert k == 3 and torch.captures == [3]
    assert math.isclose(med, 2.0 / 4)


def test_event_timing_is_untouched_by_the_graph_path(torch):
    b = common.Bench(lambda: torch.run(eager_ms=0.02, graph_ms=0.01))
    med, _, _ = common.time_cuda(b, 2, 9)
    assert math.isclose(med, 0.02) and torch.captures == []


def test_capture_keep_clones_each_output(torch):
    b = common.Bench(lambda: torch.run(eager_ms=1.0, graph_ms=1.0))
    _, outs = common.capture(b, 4, keep=True)
    assert outs == ["copy"] * 4


def test_launch_graph_builds_a_replay_with_divisor_100(torch, monkeypatch):
    import launch

    t = sys.modules["torch"]
    t.zeros = lambda *a, **k: types.SimpleNamespace(
        add_=lambda v: torch.run(eager_ms=0.008, graph_ms=0.002)
    )
    eager = launch.build({"params": {"family": "launch"}})
    graph = launch.build(LAUNCH_GRAPH)
    assert eager.divisor == graph.divisor == 100
    assert torch.captures == [100]
    before = torch.now
    graph.fn()
    assert math.isclose(torch.now - before, 0.2)


def _run(monkeypatch, capsys, ws, **over):
    monkeypatch.setattr(common, "time_cuda", lambda b, w, i: (0.5, 0.4, 0.6))
    monkeypatch.setattr(common, "time_graph", lambda b, w, i: (0.25, 0.2, 0.3, 7))
    monkeypatch.setattr(common, "profile_kernels", lambda b: [])
    monkeypatch.setattr(common, "capture_env", lambda: dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", dict)
    monkeypatch.setattr(run_suite, "builder_for", lambda w: lambda w2: object())
    monkeypatch.setattr(
        run_suite, "load_card_numbers", lambda p: {"bw_gb_s": 1.0, "bf16_tflops": 1.0}
    )
    rc = run_suite.run(_args(**over), ws)
    out = capsys.readouterr()
    return rc, [json.loads(x) for x in out.out.splitlines()], out.err


WS = [
    {"workload_id": "launch.empty", "kind": "launch", "dtype": None, "params": {}},
    LAUNCH_GRAPH,
]


def test_graph_run_records_the_method_and_k_and_skips_launch_graph(monkeypatch, capsys):
    rc, rows, err = _run(monkeypatch, capsys, WS, timing="graph")
    assert rc == 0 and len(rows) == 1
    r = rows[0]
    assert (r["workload_id"], r["value"], r["iqr"]) == (
        "launch.empty",
        0.25,
        [0.2, 0.3],
    )
    assert (r["timing"], r["graph_calls"]) == ("cuda_graph/v1", 7)
    assert "SKIP" in err and "launch.graph" in err


def test_event_run_keeps_the_old_line_shape(monkeypatch, capsys):
    for over in ({}, {"timing": "events"}):
        rc, rows, _ = _run(monkeypatch, capsys, WS, **over)
        assert rc == 0
        assert {r["workload_id"] for r in rows} == {"launch.empty", "launch.graph"}
        for r in rows:
            assert "timing" not in r and "graph_calls" not in r
            Measurement.model_validate(r)


def test_cli_accepts_timing_and_refuses_other_methods():
    assert run_suite.main(["--dry-run", "--timing", "graph"]) == 0
    with pytest.raises(SystemExit):
        run_suite.main(["--dry-run", "--timing", "wallclock"])


def _line(**over) -> dict:
    w = {"workload_id": "launch.empty"}
    d = run_suite.make_measurement(
        args=_args(),
        w=w,
        median_ms=0.008,
        q25_ms=0.007,
        q75_ms=0.009,
        kernels=[],
        env=dict(ENV),
        start_utc="2026-12-05T12:00:00Z",
        anomaly=None,
    )
    return {**d, **over}


def test_schema_keeps_old_lines_and_never_scores_a_graph_line():
    Measurement.model_validate(_line())
    Measurement.model_validate(_line(timing="cuda_events/v1"))
    with pytest.raises(ValidationError, match="graph-timed line"):
        Measurement.model_validate(_line(timing="cuda_graph/v1", graph_calls=7))
    with pytest.raises(ValidationError, match="needs graph_calls"):
        Measurement.model_validate(_line(timing="cuda_graph/v1"))
    with pytest.raises(ValidationError, match="needs graph_calls"):
        Measurement.model_validate(_line(graph_calls=7))
    with pytest.raises(ValidationError):
        Measurement.model_validate(_line(timing="cuda_graph/v2", graph_calls=7))
    with pytest.raises(ValidationError):
        Measurement.model_validate(_line(timing="cuda_graph/v1", graph_calls=0))
    assert _rule_field("Value error, graph-timed line (x)") == "timing"
    assert _rule_field("Value error, timing cuda_graph/v1 needs graph_calls") == (
        "graph_calls"
    )


def test_a_failed_capture_is_a_skip_not_a_line(torch, monkeypatch):
    @contextlib.contextmanager
    def broken(g):
        raise RuntimeError("operation not permitted when stream is capturing")
        yield

    monkeypatch.setattr(sys.modules["torch"].cuda, "graph", broken)
    b = common.Bench(lambda: torch.run(eager_ms=0.02, graph_ms=0.01))
    with pytest.raises(common.Skip, match="capture failed"):
        common.time_graph(b, 1, 3)
