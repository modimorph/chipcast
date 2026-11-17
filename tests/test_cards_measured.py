"""S13: a card field keeps its datasheet value and may carry a `measured` sub-key beside it.

Rule (lead decision, 18 Nov 2026): a field is EITHER a spec field (https source + date, checked
in `test_cards.py`) OR carries a measured number whose `run_id` is a stored run on origin/ledger.
The two kinds never replace each other.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from chipcast.schema import Card

ROOT = Path(__file__).resolve().parents[1]
CARDS = sorted((ROOT / "cards").glob("*.yaml"))


def ledger_files() -> set[str]:
    p = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "origin/ledger"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, f"origin/ledger is not available: {p.stderr.strip()}"
    return set(p.stdout.split())


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_measured_values_sit_beside_a_spec_value_and_name_a_ledger_run(path):
    card = Card.model_validate(yaml.safe_load(path.read_text()))
    with_measured = [(n, f) for n, f in card.iter_fields() if f.measured is not None]
    files = ledger_files() if with_measured else set()
    for name, f in with_measured:
        m = f.measured
        assert m is not None
        assert m.provenance == "measured", name
        # the datasheet number is still there, with its own URL source and date
        assert f.provenance == "spec" and f.value is not None, name
        assert f.source and f.source.startswith("https://") and f.date, name
        # the run exists on origin/ledger, for this chip
        rel = f"ledger/measurements/{card.chip}/{m.run_id}.jsonl"
        assert rel in files, f"{name}: run {m.run_id} is not on origin/ledger"
        assert m.source.startswith(rel + "@"), name
