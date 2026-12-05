"""Issue #83: a bar whose suite holds fewer workload families of its kind than `min_families` can never be met, so `bar_file` refuses it before the freeze."""

import json

import pytest
from conftest import make_pred

from chipcast.predictors.llmfit_estimate import ROOT
from chipcast.prereg import BarError, bar_file, suite_families

H2D1_HOST_LINK_BAR = json.loads(
    '{"class":"transferable","comparison":"at_most","instr_match":"unknown",'
    '"kind":"copy_h2d","metric":"mdape_pct","min_families":5,"min_n":30,'
    '"predictor":"host_link","slice":"out","suite":"h2d1","threshold":10.0,'
    '"tier":"T0","transfer_mode":"zero_shot"}'
)
OREF_BLIND_BAR = json.loads(
    '{"class":"transferable","comparison":"at_most","instr_match":"unknown",'
    '"kind":"moe_offload_decode","metric":"mdape_pct","min_families":5,"min_n":30,'
    '"predictor":"oref_offload","slice":"out","suite":"oref_blind","threshold":20.0,'
    '"tier":"T0","transfer_mode":"zero_shot"}'
)


def pred(bar: dict, workload_id: str):
    return make_pred(
        chip="rtx4090",
        suite=bar["suite"],
        kind=bar["kind"],
        workload_id=workload_id,
        instr_match="unknown",
        predictor={"name": bar["predictor"], "tier": "candidate", "version": "x"},
    )


def test_the_h2d1_copy_bar_has_two_families_and_is_refused():
    fams = suite_families(ROOT, "h2d1")
    assert {f for k, f in fams if k == "copy_h2d"} == {
        "copy_h2d.pinned",
        "copy_h2d.pageable",
    }
    p = [pred(H2D1_HOST_LINK_BAR, "h2d1.copy_h2d.pinned.1MiB")]
    with pytest.raises(BarError, match="2 workload families of kind copy_h2d"):
        bar_file(p, H2D1_HOST_LINK_BAR, "h2d1", fams)


def test_the_oref_blind_offload_bar_has_five_families_and_passes():
    fams = suite_families(ROOT, "oref_blind")
    p = [pred(OREF_BLIND_BAR, "oref.BG-01.tg128")]
    assert bar_file(p, OREF_BLIND_BAR, "oref_blind", fams)


def test_an_unreadable_suite_has_no_families_and_refuses(tmp_path):
    p = [pred(OREF_BLIND_BAR, "oref.BG-01.tg128")]
    with pytest.raises(BarError, match="0 workload families"):
        bar_file(
            p, OREF_BLIND_BAR, "oref_blind", suite_families(tmp_path, "oref_blind")
        )
