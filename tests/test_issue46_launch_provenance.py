"""Issue #46: no zero_shot record for roofline_floor; `launch_empty_us` provenance and unit (us)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from test_issue46_roofline_floor import MEAS, measured_card

from chipcast.loop import predict
from chipcast.schema import Card

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests/fixtures"
LAUNCH_MS = json.loads((FIX / "h100_20261120b_ms.json").read_text())["launch.empty"]
RUN = "ledger/measurements/h100_sxm/h100-20261120b.jsonl"


def launch_problems(card: Card, ledger_ms: dict[str, float]) -> list[str]:
    """Problems with `card.launch_empty_us`; `ledger_ms` maps workload_id to the stored ms value."""
    m = card.launch_empty_us
    if m is None:
        return []
    out = []
    rel = f"ledger/measurements/{card.chip}/{m.run_id}.jsonl"
    if not m.source or not m.source.startswith(rel + "@"):
        out.append(f"source {m.source!r} does not name run {m.run_id}")
    if not m.workload_id.startswith("launch."):
        out.append(f"workload_id {m.workload_id!r} is not a launch.* workload")
    stored = ledger_ms.get(m.workload_id)
    if stored is None:
        out.append(f"run {m.run_id} has no {m.workload_id}")
    elif abs(m.value - stored * 1e3) > 1e-3 * stored * 1e3:
        out.append(f"value {m.value} is not {stored} ms x 1e3 (field is microseconds)")
    return out


def card_with(value=LAUNCH_MS * 1e3, source=f"{RUN}@906185996857", wid="launch.empty"):
    d = measured_card().dump()
    d["chip"] = "h100_sxm"
    run = {
        "run_id": "h100-20261120b",
        "value": value,
        "source": source,
        "workload_id": wid,
    }
    d["launch_empty_us"] = {**MEAS, **run}
    return Card.model_validate(d)


STORED = {"launch.empty": LAUNCH_MS}


def test_a_correct_launch_value_has_no_problem():
    assert launch_problems(card_with(), STORED) == []


@pytest.mark.parametrize(
    "kw, word",
    [
        ({"value": LAUNCH_MS}, "microseconds"),  # ms copied without x 1e3
        ({"source": ""}, "source"),
        ({"source": "https://example.invalid/x"}, "source"),
        ({"wid": "gemm_bf16.1x4096x4096"}, "launch.*"),
    ],
)
def test_a_wrong_launch_value_is_caught(kw, word):
    assert any(word in p for p in launch_problems(card_with(**kw), STORED))


@pytest.mark.parametrize(
    "path", sorted(ROOT.glob("cards/*.yaml")), ids=lambda p: p.stem
)
def test_every_card_in_the_repo_is_clean_when_it_has_the_key(path):
    card = Card.model_validate(yaml.safe_load(path.read_text()))
    m = card.launch_empty_us
    if m is None:
        return
    ref = f"origin/ledger:ledger/measurements/{card.chip}/{m.run_id}.jsonl"
    p = subprocess.run(
        ["git", "show", ref], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert p.returncode == 0, p.stderr
    rows = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
    assert launch_problems(card, {r["workload_id"]: r["value"] for r in rows}) == []


def test_fixture_names_its_ledger_source():
    txt = (FIX / "h100_20261120b_ms.source.txt").read_text()
    assert "906185996857" in txt and "2d6f4bdb" in txt and "h100-20261120b.jsonl" in txt


def test_a_card_with_a_launch_value_never_yields_a_zero_shot_record(tmp_path):
    """Reviewer's demo: a real card copy with a launch value."""
    for sub in ("cards", "suites"):
        shutil.copytree(ROOT / sub, tmp_path / sub)
    d = yaml.safe_load((tmp_path / "cards/h100_sxm.yaml").read_text())
    d["launch_empty_us"] = {**MEAS, "value": 6.8, "workload_id": "launch.empty"}
    (tmp_path / "cards/h100_sxm.yaml").write_text(yaml.safe_dump(d, sort_keys=False))
    preds, abst = predict(
        tmp_path, "h100_sxm", "v0", ("roofline_floor",), version="0.6.0"
    )
    assert preds == [] and len(abst) == 56  # no record at all, so none is zero_shot
    assert all(
        a.failed_checks == ["mode"] and "zero_shot" in a.reasons[0] for a in abst
    )
