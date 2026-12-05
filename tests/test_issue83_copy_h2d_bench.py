"""Issue #83 part C: copy_h2d bench, suite h2d1, PCIe link under load and freeze order, with a fake torch and nvidia-smi."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
from conftest import ENV, measurement_dict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common
import copy_h2d
import run_suite

from chipcast import freeze_order as fo
from chipcast.h2d_suite import H2D_SUITE, h2d1_workloads
from chipcast.schema import EnvInfo, Measurement
from chipcast.workloads import MIB, analytic, render_v1

SUITE = ROOT / "suites" / "h2d1.yaml"
ROWS = common.load_suite(SUITE)
IDS = {r["workload_id"] for r in ROWS}
G1 = "h2d1.copy_h2d.pinned.1024MiB"
LINK = dict(zip(common.PCIE_KEYS, (4, 8, 4, 16)))


def row(mode="pinned", mib=1024):
    return next(r for r in ROWS if r["workload_id"] == f"h2d1.copy_h2d.{mode}.{mib}MiB")


def test_suite_file_is_the_generator_and_the_analytic_models_agree():
    ws = h2d1_workloads()
    assert SUITE.read_text(encoding="utf-8") == render_v1(H2D_SUITE, ws)
    assert ROWS == [w.dump() for w in ws] and len(IDS) == 22
    for fam, pin in (("copy_h2d.pinned", 1), ("copy_h2d.pageable", 0)):
        mine = [w.params for w in ws if w.params["family"] == fam]
        assert {p["pinned"] for p in mine} == {pin}
        assert sorted(p["bytes"] for p in mine) == [2**i * MIB for i in range(11)]
    for w in ws:
        a = analytic(w)
        assert common.analytic(w.dump()) == (a.flops, a.bytes) == (0, w.params["bytes"])


def test_dry_run_lists_the_copy_h2d_rows_without_torch():
    code = (
        "import sys; sys.path.insert(0, 'bench'); import run_suite; "
        "rc = run_suite.main(['--dry-run', '--suite', 'suites/h2d1.yaml']); "
        "print('TORCH_LOADED', 'torch' in sys.modules); sys.exit(rc)"
    )
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)  # fmt: skip
    lines = [json.loads(x) for x in p.stdout.splitlines() if x.startswith("{")]
    assert {x["workload_id"] for x in lines} == IDS
    assert {x["kind"] for x in lines} == {"copy_h2d"}
    assert "TORCH_LOADED False" in p.stdout and "dry run: 22 workloads" in p.stderr


class T:
    def __init__(self, log, n, pinned, device):
        self.log, self.n, self.pinned, self.device = log, n, pinned, device

    def is_pinned(self):
        return self.pinned

    def fill_(self, v):
        self.log.append("fill")

    def copy_(self, src, non_blocking=False):
        self.log.append(("copy", src.n, src.pinned, self.device, non_blocking))


def fake_torch(log, cuda=True, pin_error=None, pins=True):
    def empty(n, dtype=None, pin_memory=False, device="cpu"):
        if pin_memory and pin_error:
            raise RuntimeError(pin_error)
        return T(log, n, pin_memory and pins, device)

    t = types.ModuleType("torch")
    t.uint8, t.empty = "uint8", empty
    t.cuda = types.SimpleNamespace(is_available=lambda: cuda, synchronize=lambda: log.append("sync"))  # fmt: skip
    return t


@pytest.mark.parametrize("mode,pinned", [("pinned", True), ("pageable", False)])
def test_the_bench_copies_host_bytes_into_a_device_buffer(monkeypatch, mode, pinned):
    log: list = []
    monkeypatch.setitem(sys.modules, "torch", fake_torch(log))
    copy_h2d.build(row(mode)).fn()
    assert log == ["fill", ("copy", 1024 * MIB, pinned, "cuda", True)]


SKIPS = [({"cuda": False}, "no CUDA device"), ({"pin_error": "cudaErrorMemoryAllocation"}, "pinned=True"), ({"pins": False}, "not pinned")]  # fmt: skip


@pytest.mark.parametrize("kw,match", SKIPS)
def test_backend_and_pinned_allocation_failures_are_skips(monkeypatch, kw, match):
    log: list = []
    monkeypatch.setitem(sys.modules, "torch", fake_torch(log, **kw))
    with pytest.raises(common.Skip, match=match):
        copy_h2d.build(row())
    assert not [x for x in log if x[0] == "copy"]


def test_the_suite_prints_skip_and_writes_no_line(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "torch", fake_torch([], pin_error="no pinned"))
    monkeypatch.setattr(common, "capture_env", lambda: dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", dict)
    monkeypatch.setattr(run_suite, "load_card_numbers", lambda p: {})
    assert run_suite.run(types.SimpleNamespace(card="x"), [row()]) == 0
    out = capsys.readouterr()
    assert out.out == "" and f'SKIP {{"workload_id": "{G1}"' in out.err


def busy(log):
    return types.SimpleNamespace(divisor=1, fn=lambda: log.append("copy"))


def test_the_link_is_read_while_copies_run(monkeypatch, capsys):
    log: list = []
    monkeypatch.setitem(sys.modules, "torch", fake_torch(log))
    smi = lambda f: log.append("smi") or ["4", "8", "4", "16"]
    monkeypatch.setattr(common, "_smi", smi)
    assert common.sample_loaded_pcie(busy(log), lead_s=0.05) == LINK
    work = [x for x in log if x != "smi"]
    assert "copy" in log[: log.index("smi")] and work == ["copy", "sync"] * (
        len(work) // 2
    )
    assert "PCIE below max under load" in capsys.readouterr().err
    monkeypatch.setattr(common, "_smi", lambda f: ["4", "16", "4", "16"])
    assert common.sample_loaded_pcie(busy([]), lead_s=0)["loaded_pcie_link_width"] == 16
    assert "PCIE" not in capsys.readouterr().err


BAD = [(lambda f: ["[N/A]", "16", "4", "16"], "refusing to invent"), (lambda f: ["4", "16"], "nvidia-smi gave"), (lambda f: time.sleep(5), "no PCIe read within 0.1 s")]  # fmt: skip


@pytest.mark.parametrize("smi,why", BAD)
def test_a_bad_or_hung_read_gives_no_sample(monkeypatch, capsys, smi, why):
    monkeypatch.setitem(sys.modules, "torch", fake_torch([]))
    monkeypatch.setattr(common, "_smi", smi)
    assert common.sample_loaded_pcie(busy([]), lead_s=0, max_s=0.1) == {}
    assert "PCIE unavailable" in (err := capsys.readouterr().err) and why in err


def test_link_fields_reach_copy_h2d_lines_only_and_validate(monkeypatch):
    monkeypatch.setattr(common, "sample_loaded_pcie", lambda b: {"pcie": b})
    monkeypatch.setattr(common, "sample_loaded_clock", lambda b, ms: {"clock": ms})
    assert run_suite.loaded_env("copy_h2d", 1, 2.0) == {"pcie": 1}
    assert run_suite.loaded_env("gemm", 1, 2.0) == {"clock": 2.0}
    assert run_suite.loaded_env("copy", 1, 2.0) == {}
    EnvInfo.model_validate(ENV)
    assert EnvInfo.model_validate({**ENV, **LINK}).loaded_pcie_link_width == 8
    with pytest.raises(ValueError):
        EnvInfo.model_validate({**ENV, "loaded_pcie_link_width": "x8"})
    m = measurement_dict()
    Measurement.model_validate({**m, "env": {**m["env"], **LINK}})


def test_new_ids_need_a_freeze_but_are_not_held_out():
    for r in ROWS:
        assert fo.guarded(r) and fo.guarded({"workload_id": r["workload_id"]})
        assert not fo.held(r) and not common.held_out(r) and common.needs_freeze(r)
    assert fo.guarded({"workload_id": "x", "kind": "copy_h2d", "params": {}})
    assert not fo.guarded({"workload_id": "copy.1GiB"})


def test_run_side_refuses_new_ids_that_no_earlier_freeze_covers(monkeypatch):
    now, s = dt.datetime.now(dt.UTC), dt.timedelta(seconds=1)
    monkeypatch.setattr(fo, "open_ledger", lambda repo: "led")
    for t, cover, ok in ((now - s, set(), 0), (now - s, {G1}, 0), (now + s, IDS, 0), (now - s, IDS, 1)):  # fmt: skip
        monkeypatch.setattr(fo, "frozen_cover", lambda *a, t=t, c=cover: (t, c))
        assert (run_suite.freeze_order_guard("rtx4090", "h2d1.rtx4090.x", ROWS) is None) is bool(ok)  # fmt: skip
    relabeled = [dict(row(), workload_id="look.alike")]
    assert "not its suite's row" in run_suite.freeze_order_guard(
        "rtx4090", "F", relabeled
    )
    monkeypatch.setitem(sys.modules, "chipcast", None)
    assert "refused" in run_suite.freeze_order_guard(
        "rtx4090", "F", [row("pageable", 1)]
    )


def test_store_side_refuses_a_measured_new_id_that_no_freeze_covers(
    monkeypatch, tmp_path
):
    line = measurement_dict(workload_id=G1, freeze_id="h2d1.rtx4090.x")
    f = tmp_path / "m.jsonl"
    f.write_text(json.dumps(line) + "\n", encoding="utf-8")
    before = dt.datetime(2026, 11, 17, 10, tzinfo=dt.UTC)
    monkeypatch.setattr(fo, "frozen_cover", lambda *a: (before, IDS - {G1}))
    with pytest.raises(fo.FreezeOrderError, match="not in h2d1.rtx4090.x"):
        fo.check_measurement_file("led", "rtx4090", f)
    monkeypatch.setattr(fo, "frozen_cover", lambda *a: (before, {G1}))
    assert fo.check_measurement_file("led", "rtx4090", f) == [G1]
