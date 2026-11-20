"""Issue #16, B300: `arch` carries a source and `chipcast card lint` demands it (v0.1.1).

The B300 card says `sm_103`. NVIDIA's CUDA GPUs page lists compute capability 10.3 for it. The
schema keeps `arch: str` (older tests build cards from dicts with a plain string) and adds the
optional `arch_source` field; the linter refuses a card file without it. No model, no network.
"""

from __future__ import annotations

import copy
import datetime as dt
from pathlib import Path

import pytest
import yaml

from chipcast.cli import lint_card, main
from chipcast.runner_gate import load_routes
from chipcast.schema import Card

ROOT = Path(__file__).resolve().parents[1]
CARDS = sorted((ROOT / "cards").glob("*.yaml"))
CC_PAGE = "https://developer.nvidia.com/cuda/gpus"
EXPECTED_ARCH = {
    "rtx4090": "sm_89",
    "h100_sxm": "sm_90",
    "h200": "sm_90",
    "b200": "sm_100",
    "b300": "sm_103",
}


def raw(chip: str) -> dict:
    return yaml.safe_load((ROOT / "cards" / f"{chip}.yaml").read_text())


def write(tmp_path: Path, data: dict) -> Path:
    p = tmp_path / f"{data['chip']}.yaml"
    p.write_text(yaml.safe_dump(data, sort_keys=False))
    return p


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_every_card_has_a_sourced_arch(path):
    card = Card.model_validate(yaml.safe_load(path.read_text()))
    assert card.arch == EXPECTED_ARCH[card.chip]
    src = card.arch_source
    assert src is not None
    assert src.value == card.arch
    assert src.source == CC_PAGE
    assert src.date and dt.date.fromisoformat(src.date)
    assert src.provenance == "spec" and src.verified is False
    assert lint_card(path, require_arch_source=True)[0] == []


def test_the_b300_arch_is_sourced_to_the_nvidia_page_and_says_what_is_unchecked():
    src = raw("b300")["arch_source"]
    assert src["value"] == "sm_103" and src["source"] == CC_PAGE
    assert "10.3" in src["note"] and "Not checked on a real B300" in src["note"]


def test_lint_refuses_a_card_without_an_arch_source(tmp_path):
    data = copy.deepcopy(raw("b300"))
    del data["arch_source"]
    problems, _, _ = lint_card(write(tmp_path, data), require_arch_source=True)
    assert problems == ["arch: 'sm_103' has no source (add an `arch_source` field)"]


def test_lint_refuses_a_null_arch_source(tmp_path):
    data = copy.deepcopy(raw("b300"))
    data["arch_source"] = {"value": None, "provenance": "spec"}
    problems, _, _ = lint_card(write(tmp_path, data), require_arch_source=True)
    assert len(problems) == 1 and problems[0].startswith("arch: 'sm_103' has no source")


def test_lint_refuses_an_arch_source_that_names_another_arch(tmp_path):
    data = copy.deepcopy(raw("b300"))
    data["arch_source"]["value"] = "sm_100"
    problems, _, _ = lint_card(write(tmp_path, data), require_arch_source=True)
    assert problems == ["arch_source: value 'sm_100' is not the arch 'sm_103'"]


def test_lint_refuses_a_spec_arch_source_that_is_not_a_url(tmp_path):
    data = copy.deepcopy(raw("b300"))
    data["arch_source"]["source"] = "my memory"
    problems, _, _ = lint_card(write(tmp_path, data), require_arch_source=True)
    assert problems == ["arch_source: a spec source must be an http(s) URL"]


def test_lint_refuses_a_future_arch_source_date(tmp_path):
    data = copy.deepcopy(raw("b300"))
    problems, _, _ = lint_card(
        write(tmp_path, data), dt.date(2026, 11, 19), require_arch_source=True
    )
    assert problems == ["arch_source: date 2026-11-20 is in the future"]


def test_the_arch_source_is_not_one_of_the_thirteen_numeric_fields():
    # the count is pinned by older tests; arch is a label, not a measured or spec number
    assert len(Card.model_validate(raw("b300")).iter_fields()) == 13


def test_b300_stays_out_of_every_route():
    assert "b300" not in load_routes(ROOT / "config" / "chips.yaml")


def test_the_library_default_stays_lenient_for_older_callers(tmp_path):
    data = copy.deepcopy(raw("b300"))
    del data["arch_source"]
    assert lint_card(write(tmp_path, data))[0] == []
    # but a card that carries an arch_source is checked either way
    data = copy.deepcopy(raw("b300"))
    data["arch_source"]["value"] = "sm_100"
    assert lint_card(write(tmp_path, data))[0] != []


def test_the_command_line_demands_the_source(tmp_path, capsys):
    data = copy.deepcopy(raw("b300"))
    good = write(tmp_path, data)
    assert main(["card", "lint", str(good)]) == 0
    del data["arch_source"]
    bad = write(tmp_path, data)
    assert main(["card", "lint", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "arch: 'sm_103' has no source (add an `arch_source` field)" in out
