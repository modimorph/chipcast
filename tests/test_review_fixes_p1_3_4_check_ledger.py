"""Review 20 Nov 2026, P1-3 (tier is re-derived), P1-4 (settle and check_ledger agree on a
self-witnessed rented record) and the P2 on a settled row without a freeze_id."""

from __future__ import annotations

import json

import check_ledger
import pytest
from ledger_support import T0, World, no_socket  # noqa: F401
from test_issue17_check_ledger import problems, rewrite, s

from chipcast.score import load_records, order_unproven_count
from chipcast.settle import settle_run, unproven_rented

pytestmark = pytest.mark.usefixtures("no_socket")


def honest_world():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    return w, fr, res


# ------------------------------------------------------------ P1-3: tier and friends


def test_an_honest_provider_record_passes():
    w, _fr, res = honest_world()
    assert res.tier == "T1" and problems(w) == []


@pytest.mark.parametrize(
    "field, value, text",
    [
        ("tier", "T3", "tier T3 re-derives as T1"),  # the review's relabel to "blind"
        ("tier", "T0", "tier T0 re-derives as T1"),
        ("tier", "T2", "tier T2 re-derives as T1"),
        (
            "precondition_violated",
            True,
            "precondition_violated=True re-derives as False",
        ),
    ],
)
def test_a_relabelled_settlement_fails_with_the_field_named(field, value, text):
    w, _fr, _res = honest_world()
    assert problems(w) == []
    rewrite(w, lambda r: r.update({field: value}))
    found = problems(w)
    assert any(text in p for p in found), found


def test_a_flipped_slice_or_instr_match_fails():
    w, _fr, res = honest_world()
    other_slice = "in" if res.slice == "out" else "out"
    other_match = "differs" if res.instr_match_observed != "differs" else "same"
    rewrite(w, lambda r: r.update(slice=other_slice))
    assert any(f"slice {other_slice} differs" in p for p in problems(w))
    w2, _fr2, _res2 = honest_world()
    rewrite(w2, lambda r: r.update(instr_match_observed=other_match))
    found = problems(w2)
    assert any(f"instr_match_observed {other_match} re-derives" in p for p in found), (
        found
    )


def test_the_own_machine_stays_t0_and_passes():
    w = World()
    fr = w.freeze(T0, w.preds(chip="rtx4090"), chip="rtx4090")
    w.measure(
        fr,
        chip="rtx4090",
        provider="pc4090",
        provider_start=None,
        end=T0 + s(600),
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert res.tier == "T0" and problems(w) == []
    rewrite(w, lambda r: r.update(tier="T1"))
    assert any("tier T1 re-derives as T0" in p for p in problems(w))


# ------------------------------------------------------------ P1-4: one rule for both


def self_world():
    """The first rented run has no usable provider start time (risk R16)."""
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=None, end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    return w, fr, res


def test_settle_writes_a_self_witnessed_rented_row_and_check_ledger_accepts_it():
    w, _fr, res = self_world()
    # what the review saw settle write
    assert (res.ok, res.order_witness, res.tier, res.order_proven) == (
        True,
        "self",
        "T1",
        False,
    )
    assert unproven_rented(res.tier, res.order_witness)
    notes: list[str] = []
    assert (
        problems(w, notes=notes) == []
    )  # was: "ok=true on a rented chip with order_witness=self"
    assert any("go-bar item 1" in n and "order_witness=self" in n for n in notes)


def test_the_report_side_of_the_rule_counts_the_record_as_a_go_bar_failure():
    w, _fr, _res = self_world()
    recs = load_records(w.led)
    assert order_unproven_count(recs) == 1  # the report prints go-bar item 1: FAIL


def test_the_rule_is_one_function():
    assert unproven_rented("T1", "self") and unproven_rented("T2", "self")
    assert not unproven_rented("T1", "provider")
    assert not unproven_rented("T0", "self")  # the own machine


def test_a_forged_self_row_cannot_claim_the_order_was_proven():
    w, _fr, _res = self_world()
    rewrite(w, lambda r: r.update(order_proven=True))
    found = problems(w)
    assert any("order_proven" in p for p in found), found


def test_a_forged_provider_witness_on_a_self_measurement_fails():
    w, _fr, _res = self_world()
    rewrite(w, lambda r: r.update(order_witness="provider"))
    found = problems(w)
    assert found, (
        "a self-witnessed measurement must not be relabelled as provider-witnessed"
    )


def test_a_self_witness_that_the_measurement_does_not_declare_fails():
    """The row says ok, but the measurement line claims a provider witness that is unusable."""
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=None, claimed="provider", end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert res.ok is False  # settle refuses it
    assert problems(w) == []
    rewrite(w, lambda r: (r.update(ok=True), [c.update(ok=True) for c in r["checks"]]))
    assert any("re-runs as ok=False" in p for p in problems(w))


# ------------------------------------------------------------ P2: no KeyError traceback


def test_a_settled_row_without_freeze_id_is_reported_not_a_traceback():
    w = World()
    w.led.append("settled.jsonl", {"pred_id": "a" * 64, "run_id": "r"})
    found = problems(w)  # was: KeyError 'freeze_id'
    assert any("settled.jsonl line 1" in p and "does not validate" in p for p in found)


def test_main_prints_one_error_line_for_a_malformed_ledger_file(capsys):
    w = World()
    path = w.led.path("ledger", "settled.jsonl")
    path.write_text("[1, 2]\n")  # a row of the wrong shape
    rc = check_ledger.main(["--root", str(w.led.root)])
    cap = capsys.readouterr()
    assert rc == 1
    assert cap.err.startswith("error:") and "Traceback" not in cap.err + cap.out


def test_main_reports_a_row_without_freeze_id_and_exits_1(capsys):
    w = World()
    w.led.append("settled.jsonl", {"pred_id": "a" * 64})
    rc = check_ledger.main(["--root", str(w.led.root)])
    cap = capsys.readouterr()
    assert rc == 1 and "Traceback" not in cap.err + cap.out
    assert "FAIL check_ledger" in cap.out or cap.err.startswith("error:")


# ------------------------------------------------------------ P0 on the ledger side


def test_check_ledger_finds_a_reused_run_id_in_runs_jsonl():
    w = World()
    row = {"run_id": "rA", "freeze_id": "f", "chip": "h100_sxm", "provider": "modal"}
    w.led.append("runs.jsonl", row)
    assert not any("appears" in p for p in problems(w))
    w.led.append("runs.jsonl", row)
    found = problems(w)
    assert any("run_id rA appears 2 times" in p for p in found), found
    assert json.loads(w.led.path("ledger", "runs.jsonl").read_text().splitlines()[0])
