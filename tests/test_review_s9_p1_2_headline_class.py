"""Review S9 P1-2: feature_gap cells never reach the headline, zero-shot or not."""

from __future__ import annotations

from test_score import rec

from chipcast.score import headline_cells, score


def test_feature_gap_cells_are_not_headline_even_when_sufficient_and_zero_shot():
    gap = [
        rec(i, family=f"fam{i % 6}", klass="feature_gap", chip_tier="T2")
        for i in range(40)
    ]
    cells, _ = score(gap)
    assert any(
        c.sufficient and c.key[1] == "feature_gap" and c.key[6] == "zero_shot"
        for c in cells
    )  # the cell exists and has numbers ...
    assert headline_cells(cells) == []  # ... but it is not a headline


def test_a_transferable_cell_next_to_a_feature_gap_cell_is_the_only_headline():
    rows = [rec(i, family=f"fam{i % 6}") for i in range(40)] + [
        rec(100 + i, family=f"fam{i % 6}", klass="feature_gap") for i in range(40)
    ]
    head = headline_cells(score(rows)[0])
    assert head and {c.key[1] for c in head} == {"transferable"}
