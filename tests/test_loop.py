"""The S13 loop glue: predict on the real card and suite, store a run, update a card."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from ledger_support import T0, World, no_socket, sh  # noqa: F401
from predictor_support import make_card

from chipcast.cli import lint_card
from chipcast.loop import LoopError, card_update, code_version, predict, store_run
from chipcast.workloads import analytic, v0_workloads

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.usefixtures("no_socket")


def test_predict_covers_the_suite_and_abstains_only_on_launch():
    preds, abst = predict(ROOT, "rtx4090", version="abc123456789")
    assert len(preds) == 55
    assert [(a.predictor, a.workload_id) for a in abst] == [
        ("spec_roofline", "launch.empty")
    ]
    assert {p.transfer_mode for p in preds} == {"zero_shot"}
    assert all(
        p.chip == "rtx4090" and p.predictor.version == "abc123456789" for p in preds
    )


def test_predict_refuses_a_predictor_that_needs_another_chip():
    with pytest.raises(LoopError, match="needs a source measurement"):
        predict(ROOT, "rtx4090", predictors=("wave_scaling",), version="v")


def test_code_version_needs_a_clean_pushed_tree():
    w = World()
    assert code_version(w.repo) == sh(w.repo, "git", "rev-parse", "HEAD")[:12]
    (w.repo / "README.md").write_text("changed\n")
    with pytest.raises(LoopError, match="not clean"):
        code_version(w.repo)
    sh(w.repo, "git", "commit", "-qam", "local only")
    sh(w.repo, "git", "checkout", "-q", "--", ".")
    with pytest.raises(LoopError, match="not on origin/main"):
        code_version(w.repo)


def _rows(run_id: str, bw_ms: float, gemm_ms: float) -> str:
    by = {w.workload_id: w for w in v0_workloads()}
    rows = []
    for wid, ms in (
        ("copy.1GiB", bw_ms),
        ("gemm_bf16.8192x8192x8192", gemm_ms),
        ("gemm_bf16.4096x4096x4096", 9.0),
    ):
        assert wid in by
        rows.append(
            {"run_id": run_id, "workload_id": wid, "value": ms, "anomaly": None}
        )
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def test_card_update_stores_measured_beside_the_spec_value_and_lints(tmp_path):
    card = tmp_path / "rtx4090.yaml"
    card.write_text(
        yaml.safe_dump(
            make_card("rtx4090", "sm_89", 1008, 165.2, 330.3).dump(), sort_keys=False
        )
    )
    before = yaml.safe_load(card.read_text())
    meas = tmp_path / "m.jsonl"
    bw_ms = 2.0 * 2**30 / (900e9) * 1e3  # exactly 900 GB/s
    flops = analytic(
        next(w for w in v0_workloads() if w.workload_id == "gemm_bf16.8192x8192x8192")
    ).flops
    meas.write_text(_rows("r1", bw_ms, flops / 150e12 * 1e3))  # exactly 150 TFLOPS
    changed = card_update(
        card,
        meas,
        run_id="r1",
        source="ledger/measurements/rtx4090/r1.jsonl@abcdef123456",
        notes={"mem_bandwidth_gb_s": "extra words"},
    )
    assert len(changed) == 2  # fp8 has no measurement and gets no sub-key
    problems, _, _ = lint_card(card)
    assert problems == []
    after = yaml.safe_load(card.read_text())
    bw = after["mem_bandwidth_gb_s"]
    assert bw["measured"]["value"] == 900.0 and bw["measured"]["run_id"] == "r1"
    assert (
        bw["measured"]["provenance"] == "measured"
        and "extra words" in bw["measured"]["note"]
    )
    assert after["peak_tflops"]["bf16"]["measured"]["value"] == 150.0
    assert after["peak_tflops"]["fp8"].get("measured") is None
    # the spec side is byte-for-byte what it was
    for key in ("value", "provenance", "source", "date", "verified", "note"):
        assert bw.get(key) == before["mem_bandwidth_gb_s"].get(key)
    # same run again: no change; a later run replaces the measured entry only
    assert card_update(card, meas, run_id="r1", source="x") == []
    assert len(card_update(card, meas, run_id="r2", source="y")) == 2
    again = yaml.safe_load(card.read_text())
    assert again["mem_bandwidth_gb_s"]["measured"]["run_id"] == "r2"
    assert again["mem_bandwidth_gb_s"]["value"] == 1008


def test_store_run_stamps_stores_and_pushes():
    w = World()
    w.tsa.set_time(T0)
    f = Path(__import__("tempfile").mkdtemp()) / "measurements.jsonl"
    f.write_text('{"workload_id":"a","value":1.0}\n')
    t, ots_ok = store_run(w.led, w.net, "rtx4090", "run-9", f)
    assert t == T0 and ots_ok
    for ext in ("jsonl", "tsr", "ots"):
        assert w.led.path("ledger", "measurements", "rtx4090", f"run-9.{ext}").exists()
    assert w.led.remote_head() == w.led.head()


def test_store_run_without_a_stamp_stores_nothing():
    w = World()
    head = w.led.head()
    w.net.tsa_fails = True
    f = Path(__import__("tempfile").mkdtemp()) / "m.jsonl"
    f.write_text('{"workload_id":"a","value":1.0}\n')
    with pytest.raises(LoopError, match="no stamp"):
        store_run(w.led, w.net, "rtx4090", "run-9", f)
    assert w.led.head() == head
    assert not w.led.path("ledger", "measurements", "rtx4090", "run-9.jsonl").exists()
