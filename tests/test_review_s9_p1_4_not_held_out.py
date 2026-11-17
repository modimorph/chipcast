"""Review S9 P1-4: a record that is not held out is never scored, in any transfer mode."""

from __future__ import annotations

import pytest
from test_score import rec

from chipcast.score import score, split_eligible

NOT_HELD = "not held out (chip+workload measured before the freeze)"


def test_zero_shot_record_with_held_out_false_is_dropped_and_counted():
    keep, dropped = split_eligible([rec(0, held_out=False)])
    assert keep == [] and dropped == {NOT_HELD: 1}


@pytest.mark.parametrize("mode", ["zero_shot", "calibrated"])
def test_not_held_out_records_do_not_count_toward_n(mode):
    held = [rec(i, family=f"fam{i % 6}", transfer_mode=mode) for i in range(25)]
    seen = [
        rec(100 + i, family=f"fam{i % 6}", transfer_mode=mode, held_out=False)
        for i in range(10)
    ]
    cells, dropped = score(held + seen)
    c = next(c for c in cells if c.key[4] == "all" and c.key[6] == mode)
    assert c.n == 25 and not c.sufficient  # 25 + 10 would have passed n >= 30
    assert sum(dropped.values()) == 10


def test_the_own_machine_is_exempt():
    keep, dropped = split_eligible(
        [rec(0, chip="rtx4090", chip_tier="T0", order_witness="self", held_out=False)]
    )
    assert len(keep) == 1 and dropped == {}
