"""Issue #64: kernel_mismatch flag, true-negative fixture, counts over stored lines."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from chipcast import kernel_sanity as ks
from chipcast.freeze_order import truth
from chipcast.report import _kernel_sanity_text

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "kernel_sanity_counts.py"
_spec = importlib.util.spec_from_file_location("kernel_sanity_counts", SCRIPT)
counts_script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(counts_script)

FIX = Path(__file__).parent / "fixtures" / "kernel_sanity" / "stored_lines.jsonl"
ARCHS = {"h100_sxm": "90", "rtx4090": "89"}


def lines():
    return [json.loads(x) for x in FIX.read_text().splitlines() if x]


def state_of(chip, wid):
    ln = next(x for x in lines() if x["chip"] == chip and x["workload_id"] == wid)
    return ks.kernel_state((k["name"] for k in ln["kernels"]), ARCHS[chip])


@pytest.mark.parametrize(
    "name,tags",
    [
        ("nvjet_sm90_tst_128x64_64x8_1x2_h_bz_NNT", {"90"}),
        ("cudnn_generated_fort_native_sdpa_sm80_flash_fprop", {"80"}),
        ("sm89_xmma_gemm_e4m3bf16", {"89"}),
        ("cutlass::arch::Sm100_gemm", {"100"}),
        ("kernel_sm_90a_x", {"90"}),
        ("ampere_bf16_s16816gemm_bf16_128x64", set()),
        ("void cudnn::fusion::lean_reduction_kernel<false>", set()),
        ("gemsm80x", set()),
        ("helper_sm80softmax", set()),  # a tag needs a boundary after the number
        ("sm90foo", set()),
        ("x_sm_100a_y", {"100"}),
        ("x_sm080_y", set()),  # leading zero: not a canonical tag
        ("x_sm\u0668\u0660_y", set()),  # Arabic-Indic digits
        ("x_sm\uff18\uff10_y", set()),  # fullwidth digits
        ("x_\u017fm80_y", set()),  # long s matches "s" only under Unicode case folding
    ],
)
def test_arch_tags(name, tags):
    assert ks.arch_tags(name) == tags


def test_target_arch():
    assert ks.target_arch("sm_90") == "90"
    assert ks.target_arch("sm_90a") == "90"
    for bad in ("hopper", "junk_sm90foo", "sm_90 sm_80"):
        with pytest.raises(ValueError):
            ks.target_arch(bad)
    archs = ks.card_archs(ROOT / "cards")  # every card has a readable arch
    assert archs["h100_sxm"] == "90" and archs["rtx4090"] == "89"


def test_true_negative_matching_kernel_is_not_flagged():
    assert state_of("h100_sxm", "gemm_bf16.1024x1024x1024") == ks.MATCHED
    assert state_of("rtx4090", "gemm_fp8.2048x2048x2048") == ks.MATCHED


def test_known_bad_is_flagged_and_no_tag_or_no_name_is_not():
    assert state_of("h100_sxm", "attn_decode.b1.kv1024") == ks.FLAGGED  # known bad
    assert state_of("rtx4090", "gemm_bf16.1024x1024x1024") == ks.UNTAGGED
    assert state_of("h100_sxm", "copy.1GiB") == ks.NO_NAME


def test_counts_over_fixture_lines_show_both_sides():
    counts, flagged = ks.count_lines(lines(), ARCHS, ks.Counter())
    assert counts[("h100_sxm", ks.FLAGGED)] == 1
    assert counts[("h100_sxm", ks.MATCHED)] == 1
    assert counts[("h100_sxm", ks.NO_NAME)] == 1
    assert counts[("rtx4090", ks.FLAGGED)] == 0
    assert flagged == [("h100_sxm", "h100-20261120b", "attn_decode.b1.kv1024")]


def test_unknown_chips_are_skipped():
    counts, flagged, skips = scan([row(chip="b200", kernels=[{"name": "sm80"}])])
    assert not counts and not flagged and skips[ks.UNKNOWN_CHIP] == 1


def row(**kw):
    return {"chip": "h100_sxm", "workload_id": "w", "run_id": "r", **kw}


def scan(rows):
    skips = ks.Counter()
    counts, flagged = ks.count_lines(rows, ARCHS, skips)
    return counts, flagged, skips


@pytest.mark.parametrize(
    "row",
    [
        {"chip": "h100_sxm", "workload_id": "w", "kernels": k}
        for k in (None, [{"instr_class": "x"}], [{"name": None}], "sm80")
    ]
    + [None, 5, [], {"chip": "h100_sxm", "kernels": []}],
)
def test_unreadable_lines_are_counted_not_crashed(row):
    counts, flagged, skips = scan([row])
    assert not counts and not flagged and skips[ks.UNREADABLE] == 1


def test_held_out_id_is_never_scanned_or_printed():
    wid = min(truth()[1])  # a held-out id from the package generator; nothing is run
    rows = [
        {"chip": "h100_sxm", "workload_id": wid, "kernels": k}
        for k in ([{"name": "sm80_a"}], None)  # the second is skipped before it is read
    ]
    counts, flagged, skips = scan(rows)
    assert not counts and not flagged and skips[ks.HELD_OUT] == 2
    assert not skips[ks.UNREADABLE]
    assert wid not in "\n".join(ks.section(counts, flagged, skips))


def test_section_wording():
    counts, flagged, skips = scan([*lines(), row(chip="b200", kernels=[])])
    text = "\n".join(ks.section(counts, flagged, skips))
    assert "| h100_sxm | 1 | 1 | 0 | 1 |" in text
    assert "were NOT checked" in text and "No readable card for the chip: 1" in text
    assert "0 kept out of claims" in text
    assert "two architectures is flagged" in text and "flagged for review" in text
    assert not any(w in text.lower() for w in ("wrong", "mismatch", "proven"))
    assert "Lines read: 6. Counted: 5." in text
    assert ks.kernel_state(["a_sm89_b", "c_sm80_d"], "89") == ks.FLAGGED
    assert "No measurement lines were read" in ks.section({}, [], ks.Counter())[-2]


def test_reader_counts_bad_json_and_bad_card(tmp_path):
    d = tmp_path / "m" / "h100_sxm"
    d.mkdir(parents=True)
    (d / "r.jsonl").write_text('{"a": 1}\nnot json\n[1]\n', encoding="utf-8")
    rows = ks.read_jsonl_dir(tmp_path / "m")
    assert len(rows) == 3 and rows[1] is None
    cards = tmp_path / "cards"
    cards.mkdir()
    (cards / "x.yaml").write_text("chip: x\narch: hopper\n", encoding="utf-8")
    assert ks.card_archs(cards) == {}
    skips = scan([row(chip="x", kernels=[{"name": "sm80"}])])[2]
    assert skips[ks.UNKNOWN_CHIP] == 1
    assert "No readable card for the chip: 1" in "\n".join(ks.section({}, [], skips))
    assert ks.parse_line("[" * 100_000) is None  # too deep: unreadable, not a crash


ODD = [None, [], {}, True, 7, "", "x" * 100_000]


@pytest.mark.parametrize("value", ODD, ids=lambda v: type(v).__name__)
@pytest.mark.parametrize("field", ["workload_id", "chip", "run_id", "kernels", "name"])
def test_odd_field_values_never_crash(field, value, tmp_path, monkeypatch, capsys):
    ln = row(kernels=[{"name": "sm90_a"}])
    (ln["kernels"][0] if field == "name" else ln)[field] = value
    good = value == ([] if field == "kernels" else ODD[-1])
    want = {"chip": ks.UNKNOWN_CHIP, "name": ks.UNTAGGED, "kernels": ks.NO_NAME}
    want = want.get(field, ks.MATCHED) if good else ks.UNREADABLE
    counts, flagged, skips = scan([ln])
    assert not flagged and sum(counts.values()) + sum(skips.values()) == 1
    assert counts[("h100_sxm", want)] == 1 or skips[want] == 1
    assert "Lines read: 1." in "\n".join(ks.section(counts, flagged, skips))
    d = tmp_path / "ledger" / "measurements" / "h100_sxm"
    d.mkdir(parents=True)
    (d / "r.jsonl").write_text(json.dumps(ln) + "\n", encoding="utf-8")
    led = SimpleNamespace(path=lambda *a: tmp_path.joinpath(*a), repo=ROOT)
    assert "Lines read: 1." in _kernel_sanity_text(led)
    monkeypatch.setattr(counts_script, "stored_lines", lambda ref: [ln])
    assert counts_script.main() == (0 if want == ks.MATCHED else 1)
    assert "Traceback" not in capsys.readouterr().err


def test_counts_script_errors_give_one_line_and_exit_2(monkeypatch, capsys):
    assert counts_script.main("refs/heads/no-such-ref-64") == 2
    err = capsys.readouterr().err
    assert err.startswith("Cannot read refs/heads/no-such-ref-64:")
    assert err.count("\n") == 1 and "Traceback" not in err
    monkeypatch.setattr(counts_script, "stored_lines", lambda ref: {}["k"])
    assert counts_script.main() == 2
    assert capsys.readouterr().err == "Cannot run: KeyError: 'k'\n"
    monkeypatch.setattr(counts_script, "stored_lines", lambda ref: [None, "x"])
    assert counts_script.main() == 1  # unreadable only: nothing was compared
    assert "Nothing was checked" in capsys.readouterr().err
