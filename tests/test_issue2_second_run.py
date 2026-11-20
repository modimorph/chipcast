"""Issue #2: a second measurement run under the SAME freeze, after a first run that settled with
`order_witness: self` (the empty app id, 20 Nov 2026), is accepted by `settle`, scored by
`score`, and passes `check_ledger`. Nothing in the rules is bent: run A stays on the ledger as a
self-witnessed, unscored settlement; run B has the provider witness and is the scored one.
The first run was measured AFTER the freeze, so it does not take `held_out` away from run B."""

from __future__ import annotations

import datetime as dt

import check_ledger
import pytest
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.score import load_records, split_eligible
from chipcast.settle import settle_run

W = "gemm_bf16.4096x4096x4096"
pytestmark = pytest.mark.usefixtures("no_socket")


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def world_with_two_runs():
    w = World()
    fr = w.freeze(T0)
    # run A: the lines carry no job id the provider answer can be matched with, so the claim
    # "provider" has no usable record (what happened to h100-20261120a)
    w.measure(
        fr,
        provider_start=None,
        claimed="provider",
        end=T0 + s(900),
        run_id="run-A",
        values={W: 1.50},
    )
    settle_run(w.led, fr.freeze_id, "run-A", publish=False, net=w.net)
    # run B: the job id is the app id, the provider record is stored and stamped
    w.measure(
        fr,
        provider_start=T0 + s(1200),
        end=T0 + s(1800),
        run_id="run-B",
        job_id="ap-b",
        values={W: 1.10},
    )
    settle_run(w.led, fr.freeze_id, "run-B", publish=False, net=w.net)
    return w, fr


def test_the_second_run_settles_with_the_provider_witness_and_the_first_stays_self():
    w, _ = world_with_two_runs()
    recs = load_records(w.led)
    by_run = {r.run_id: r for r in recs}
    assert set(by_run) == {"run-A", "run-B"}
    rows = {
        r["measurement"]["run_id"]: r
        for r in (
            __import__("json").loads(x)
            for x in w.led.path("ledger", "settled.jsonl").read_text().splitlines()
        )
    }
    assert rows["run-A"]["order_witness"] == "self" and not rows["run-A"]["ok"]
    assert rows["run-B"]["order_witness"] == "provider" and rows["run-B"]["ok"]
    assert rows["run-B"]["t_freeze_tsa"] < rows["run-B"]["t_start_provider"]


def test_only_the_provider_witnessed_run_is_scored_and_it_is_held_out():
    w, _ = world_with_two_runs()
    keep, dropped = split_eligible(load_records(w.led))
    assert [r.run_id for r in keep] == ["run-B"]
    assert sum(dropped.values()) == 1  # run A, under its own reason
    settled = [
        __import__("json").loads(x)
        for x in w.led.path("ledger", "settled.jsonl").read_text().splitlines()
    ]
    # run A was stamped after the freeze, so it does not make run B "seen before the freeze"
    assert all(r["held_out"] for r in settled)


def test_check_ledger_passes_with_both_runs(tmp_path):
    w, _ = world_with_two_runs()
    notes: list[str] = []
    problems = check_ledger.check_ledger(w.led.root, trust=w.tsa.trust(), notes=notes)
    assert problems == [], problems
    assert any(
        "order_witness=self" in n for n in notes
    )  # run A is reported, not hidden
