"""Issue #33: every line of the plan errata names a DECISIONS.md heading that exists."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def headings() -> list[str]:
    return [
        ln.lstrip("#").strip()
        for ln in (ROOT / "DECISIONS.md").read_text(encoding="utf-8").splitlines()
        if ln.startswith("#")
    ]


def errata_lines() -> list[str]:
    text = (ROOT / "docs" / "PLAN-ERRATA-V3.md").read_text(encoding="utf-8")
    return [ln for ln in text.splitlines() if ln.startswith("- ")]


def unmatched(lines: list[str], heads: list[str]) -> list[str]:
    bad = []
    for ln in lines:
        refs = re.findall(r'"([^"]+)"', ln.split("DECISIONS.md:", 1)[-1])
        if "DECISIONS.md:" not in ln or not refs:
            bad.append(f"no DECISIONS.md reference: {ln[:60]}")
            continue
        bad += [f"no heading {r!r}" for r in refs if not any(r in h for h in heads)]
    return bad


def test_every_errata_line_names_a_heading_that_exists():
    lines = errata_lines()
    assert len(lines) >= 8  # the eight items of issue #33
    assert unmatched(lines, headings()) == []


def test_the_check_catches_a_renamed_heading_and_a_line_without_one():
    heads = [h for h in headings() if "N2" not in h]  # mutation: the heading is gone
    assert any("N2" in b for b in unmatched(errata_lines(), heads))
    assert unmatched(["- a claim with no pointer"], headings())
    assert unmatched(['- x. DECISIONS.md: "No such heading"'], headings())
