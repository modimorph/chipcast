"""Issue #33: `card update` edits the `measured` block in place and re-wraps nothing else."""

from __future__ import annotations

import difflib
import json
import shutil
from pathlib import Path

import yaml
from predictor_support import make_card

from chipcast.cli import lint_card
from chipcast.loop import card_update
from chipcast.workloads import analytic, v0_workloads

ROOT = Path(__file__).resolve().parents[1]
LONG_NOTE = (
    "Appendix A, 'Memory Bandwidth 1008 GB/sec'. This sentence is long on purpose so that a "
    "dump at another width folds it at other places than the file does today."
)


def _measurements(path: Path, run_id: str, bw_gb_s: float, bf16_tflops: float) -> Path:
    by = {w.workload_id: w for w in v0_workloads()}
    copy_bytes = analytic(by["copy.1GiB"]).bytes
    flops = analytic(by["gemm_bf16.8192x8192x8192"]).flops
    rows = [
        ("copy.1GiB", copy_bytes / (bw_gb_s * 1e9) * 1e3),
        ("gemm_bf16.8192x8192x8192", flops / (bf16_tflops * 1e12) * 1e3),
    ]
    path.write_text(
        "\n".join(
            json.dumps(
                {"run_id": run_id, "workload_id": w, "value": v, "anomaly": None}
            )
            for w, v in rows
        )
        + "\n"
    )
    return path


def _removed(before: str, after: str) -> list[str]:
    diff = difflib.unified_diff(
        before.splitlines(), after.splitlines(), lineterm="", n=0
    )
    return [d for d in diff if d.startswith("-") and not d.startswith("---")]


def _card_with_folded_note(tmp_path: Path) -> Path:
    data = make_card("rtx4090", "sm_89", 1008, 165.2, 330.3).dump()
    data["mem_bandwidth_gb_s"]["note"] = LONG_NOTE
    data["peak_tflops"]["bf16"]["note"] = LONG_NOTE.replace("Memory", "Peak")
    path = tmp_path / "rtx4090.yaml"
    # a card file wrapped at another width than the writer's 120 (width 60)
    path.write_text(yaml.safe_dump(data, sort_keys=False, width=60))
    return path


def test_first_update_adds_lines_and_removes_none(tmp_path):
    card = _card_with_folded_note(tmp_path)
    before = card.read_text()
    meas = _measurements(tmp_path / "m.jsonl", "r1", 900.0, 150.0)
    assert len(card_update(card, meas, run_id="r1", source="ledger/x@abc")) == 2
    after = card.read_text()
    # the only lines that go are the `measured: null` placeholders; no note is re-flowed
    assert {x[1:].strip() for x in _removed(before, after)} == {"measured: null"}
    assert LONG_NOTE.split(". ")[0] in " ".join(after.split())
    assert lint_card(card)[0] == []
    assert yaml.safe_load(after)["mem_bandwidth_gb_s"]["measured"]["value"] == 900.0


def test_a_no_op_update_changes_zero_lines(tmp_path):
    card = _card_with_folded_note(tmp_path)
    meas = _measurements(tmp_path / "m.jsonl", "r1", 900.0, 150.0)
    card_update(card, meas, run_id="r1", source="ledger/x@abc")
    before = card.read_bytes()
    assert card_update(card, meas, run_id="r1", source="ledger/x@abc") == []
    assert card.read_bytes() == before


def test_a_later_run_changes_only_measured_lines(tmp_path):
    card = _card_with_folded_note(tmp_path)
    card_update(
        card,
        _measurements(tmp_path / "m1.jsonl", "r1", 900.0, 150.0),
        run_id="r1",
        source="ledger/x@abc",
    )
    before = card.read_text()
    card_update(
        card,
        _measurements(tmp_path / "m2.jsonl", "r2", 910.0, 151.0),
        run_id="r2",
        source="ledger/y@def",
    )
    after = card.read_text()
    gone = _removed(before, after)
    assert gone, "the old measured values must be replaced"
    for line in gone:
        assert any(k in line for k in ("value:", "run_id:", "source:", "note:", "r1"))
        assert "Appendix" not in line and "dump at another" not in line
    spec_before = {
        k: v
        for k, v in yaml.safe_load(before)["mem_bandwidth_gb_s"].items()
        if k != "measured"
    }
    spec_after = {
        k: v
        for k, v in yaml.safe_load(after)["mem_bandwidth_gb_s"].items()
        if k != "measured"
    }
    assert spec_before == spec_after
    assert "r1" not in after and "r2" in after


def test_the_real_card_takes_a_new_run_without_touching_the_spec_lines(tmp_path):
    card = tmp_path / "rtx4090.yaml"
    shutil.copy(ROOT / "cards" / "rtx4090.yaml", card)
    before = card.read_text()
    meas = _measurements(tmp_path / "m.jsonl", "rtx4090-next", 920.0, 164.0)
    card_update(card, meas, run_id="rtx4090-next", source="ledger/z@123")
    after = card.read_text()
    measured_run = "rtx4090-20261118a"
    for line in _removed(before, after):
        # a removed line is one of the old measured block (it names the old run or one of its keys)
        assert any(
            k in line
            for k in ("value:", "run_id:", "workload_id:", "source:", "date:", "note:")
        ), line
    assert (
        measured_run
        not in after.split("mem_bandwidth_gb_s:")[1].split("peak_tflops:")[0]
    )
    assert lint_card(card)[0] == []
