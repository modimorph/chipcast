from __future__ import annotations

import copy
import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from chipcast.cli import lint_card, main
from chipcast.schema import Card

ROOT = Path(__file__).resolve().parents[1]
CARDS = sorted((ROOT / "cards").glob("*.yaml"))
EXPECTED = {"rtx4090", "h100_sxm", "h200", "b200", "b300"}


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / "cards" / f"{name}.yaml").read_text())


def write(tmp_path: Path, data: dict, name: str | None = None) -> Path:
    p = tmp_path / f"{name or data['chip']}.yaml"
    p.write_text(yaml.safe_dump(data, sort_keys=False))
    return p


def test_the_five_cards_exist():
    assert {p.stem for p in CARDS} == EXPECTED


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_every_card_lints_clean(path):
    problems, filled, nulls = lint_card(path)
    assert problems == []
    assert filled + nulls == 13


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_every_non_null_field_has_url_source_and_date(path):
    card = Card.model_validate(yaml.safe_load(path.read_text()))
    for name, field in card.iter_fields():
        if field.value is not None:
            assert field.source and field.source.startswith("https://"), name
            assert field.date == "2026-11-17", name
            assert field.provenance == "spec" and field.verified is False, name
        else:
            assert field.source is None, name


def test_rtx4090_matches_state_json_bandwidth():
    # plan40/STATE.json: spec_memory_bandwidth_gb_s 1008.0
    assert load("rtx4090")["mem_bandwidth_gb_s"]["value"] == 1008


def test_dense_peaks_are_below_the_sparse_page_numbers():
    h100 = load("h100_sxm")["peak_tflops"]
    assert h100["bf16"]["value"] == pytest.approx(1979 / 2)
    assert h100["fp8"]["value"] == 1979  # page: 3,958 with sparsity
    b200 = load("b200")["peak_tflops"]
    assert b200["fp4"]["value"] == 9000 and b200["fp8"]["value"] == 4500


def test_feature_flags_split_the_generations():
    feats = {
        c: {k: v["value"] for k, v in load(c)["features"].items()} for c in EXPECTED
    }
    assert feats["rtx4090"] == {
        "tma": False,
        "wgmma": False,
        "tcgen05": False,
        "fp4": False,
        "nvlink": False,
    }
    assert feats["h100_sxm"]["wgmma"] and not feats["h100_sxm"]["tcgen05"]
    assert (
        feats["b200"]["tcgen05"] and not feats["b200"]["wgmma"] and feats["b200"]["fp4"]
    )


# ---- lint must reject bad cards


def test_lint_rejects_value_without_source(tmp_path):
    d = load("rtx4090")
    d["sm_count"]["source"] = None
    problems, *_ = lint_card(write(tmp_path, d))
    assert any("sm_count" in p for p in problems)


def test_lint_rejects_unknown_key_and_missing_field(tmp_path):
    d = load("rtx4090")
    d["surprise"] = 1
    assert lint_card(write(tmp_path, d))[0]
    d = load("rtx4090")
    del d["l2_mib"]
    assert lint_card(write(tmp_path, d))[0]


def test_lint_rejects_file_name_mismatch(tmp_path):
    problems, *_ = lint_card(write(tmp_path, load("rtx4090"), name="other"))
    assert any("file name" in p for p in problems)


def test_lint_rejects_non_url_spec_source_future_date_and_bad_number(tmp_path):
    d = load("rtx4090")
    d["sm_count"]["source"] = "from memory"
    problems, *_ = lint_card(write(tmp_path, d))
    assert any("http(s) URL" in p for p in problems)
    d = load("rtx4090")
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    d["sm_count"]["date"] = tomorrow
    assert any("future" in p for p in lint_card(write(tmp_path, d))[0])
    d = load("rtx4090")
    d["mem_bandwidth_gb_s"]["value"] = -1
    assert any("positive" in p for p in lint_card(write(tmp_path, d))[0])
    d = load("rtx4090")
    d["features"]["tma"]["value"] = 1.5
    assert lint_card(write(tmp_path, d))[0]


def test_lint_rejects_null_with_source(tmp_path):
    d = copy.deepcopy(load("b200"))
    d["sm_count"]["source"] = "https://example.test/x"
    problems, *_ = lint_card(write(tmp_path, d))
    assert any("null value" in p for p in problems)


def test_cli_exit_codes_and_module_entry(tmp_path, capsys):
    assert main(["card", "lint", "--cards-dir", str(ROOT / "cards")]) == 0
    bad = write(tmp_path, {**load("rtx4090"), "surprise": 1})
    assert main(["card", "lint", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "5 of 5 cards pass" in out
    r = subprocess.run(
        [sys.executable, "-m", "chipcast.cli", "card", "lint"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "5 of 5 cards pass" in r.stdout
