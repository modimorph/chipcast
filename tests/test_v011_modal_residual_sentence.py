"""Issue #17 (v0.1.1), Modal residual, owner option 1: one fixed sentence in every report and in
the README. The text is copied here on purpose: changing the sentence must change this test."""

from __future__ import annotations

from pathlib import Path

import pytest

from chipcast.report import MODAL_RESIDUAL_SENTENCE, render_report

ROOT = Path(__file__).resolve().parents[1]
FIXED = (
    "Residual risk of the order proof: the provider time shows that a Modal app with the "
    "frozen name started after the freeze, but Modal signs nothing, so a dishonest author "
    "could start an empty app with that name and run the real job elsewhere first."
)


def test_the_sentence_is_the_fixed_text():
    assert MODAL_RESIDUAL_SENTENCE == FIXED


@pytest.mark.parametrize("unproven", [0, 3])
def test_every_report_prints_the_sentence_once(unproven):
    md, js = render_report([], {}, title="t", order_unproven=unproven)
    assert md.count(FIXED) == 1
    assert js["go_bar_item_1"]["residual"] == FIXED
    assert ("go-bar item 1: FAIL" in md) == (unproven > 0)


def test_the_sentence_comes_before_the_go_bar_line():
    md, _ = render_report([], {}, title="t", order_unproven=2)
    assert md.index(FIXED) < md.index("go-bar item 1: FAIL (2 target records)")


def test_the_readme_carries_the_same_sentence():
    assert FIXED in (ROOT / "README.md").read_text(encoding="utf-8")
