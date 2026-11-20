"""Issue #17, lines 1-3: append guard, duplicate workload / run_id mismatch, go-bar item 1 line.

Each test failed before its fix (see the commit message) and passes after.
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
from pathlib import Path

import pytest
from conftest import measurement_dict
from ledger_support import T0, World, no_socket, sh  # noqa: F401

from chipcast.ledger import LedgerError, append_chained
from chipcast.report import write_report
from chipcast.schema import canonical_bytes
from chipcast.settle import settle_run
from chipcast.witness import tsa_stamp

pytestmark = pytest.mark.usefixtures("no_socket")

W1 = "gemm_bf16.4096x4096x4096"
W2 = "gemm_bf16.8192x8192x8192"


def s(seconds: float) -> dt.timedelta:
    return dt.timedelta(seconds=seconds)


def two_run_world() -> tuple[World, object]:
    """Two workloads frozen; run-001 settled (one line pushed); run-002 ready to settle."""
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(W1, W2)))
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), values={W1: 1.1})
    w.measure(
        fr,
        provider_start=T0 + s(130),
        end=T0 + s(700),
        run_id="run-002",
        job_id="ap-456",
        values={W2: 2.2},
    )
    assert len(settle_run(w.led, fr.freeze_id, "run-001")) == 1
    return w, fr


def snapshot(w: World) -> tuple[bytes, str]:
    path = w.led.path("ledger", "settled.jsonl")
    return path.read_bytes(), w.led.git("status", "--porcelain")


# ------------------------------------------------------------ line 1: append guard


def test_settle_refuses_a_settled_file_with_a_broken_chain():
    w, fr = two_run_world()
    path = w.led.path("ledger", "settled.jsonl")
    path.write_text(
        path.read_text().replace('"abs_pct_error":', '"abs_pct_error":9', 1)
    )
    before = snapshot(w)
    with pytest.raises(LedgerError, match="not an intact hash chain"):
        settle_run(w.led, fr.freeze_id, "run-002")
    assert snapshot(w) == before  # no partial local write
    assert w.led.remote_head() == w.led.head()


def test_settle_refuses_a_settled_file_rewritten_with_a_valid_chain():
    """The chain verifies, but the remote copy is not a prefix: only the byte check sees it."""
    w, fr = two_run_world()
    path = w.led.path("ledger", "settled.jsonl")
    row = json.loads(path.read_text().splitlines()[0])
    for k in ("prev_sha256", "sha256"):
        row.pop(k)
    row["abs_pct_error"] = 0.0  # a flattering rewrite of line 1
    row["signed_pct_error"] = 0.0
    path.unlink()
    append_chained(path, row)  # a perfectly valid one-line chain
    before = snapshot(w)
    with pytest.raises(LedgerError, match="not a byte prefix"):
        settle_run(w.led, fr.freeze_id, "run-002")
    assert snapshot(w) == before


def test_every_chained_append_runs_the_guard():
    """`Ledger.append` itself refuses (runs, spend and abstentions share the path)."""
    w, _fr = two_run_world()
    path = w.led.path("ledger", "settled.jsonl")
    path.write_text(path.read_text() + "not json\n")
    with pytest.raises(LedgerError, match="Nothing was written"):
        w.led.append("settled.jsonl", {"x": 1})
    assert path.read_text().endswith("not json\n")


def test_untouched_ledger_still_settles():
    w, fr = two_run_world()
    assert len(settle_run(w.led, fr.freeze_id, "run-002")) == 1


# ------------------------------------------------------------ line 2: E5


def store_run(w: World, fr, rows: list[dict], run_id: str, start, end) -> None:
    """Like `World.measure`, but with the exact lines given (so a repeat can be written)."""
    blob = ("\n".join(canonical_bytes(r).decode() for r in rows) + "\n").encode()
    tmp = Path(tempfile.mkdtemp(prefix="meas-")) / f"{run_id}.jsonl"
    tmp.write_bytes(blob)
    w.tsa.set_time(end)
    tsr = tsa_stamp(w.net, tmp)
    w.net.modal_apps = [
        {
            "App ID": "ap-123",
            "description": w.app_name(fr),
            "Created at": start.isoformat(),
        }
    ]
    raw = w.net.run(["modal", "app", "list", "--json"]).stdout.encode()
    rtmp = tmp.with_name(f"{run_id}.provider.json")
    rtmp.write_bytes(raw)
    w.tsa.set_time(end)
    raw_tsr = tsa_stamp(w.net, rtmp).read_bytes()
    w.led.store_measurement(
        fr.freeze_id.split(".")[1], run_id, blob, tsr.read_bytes(), raw, raw_tsr
    )
    w.led.commit_and_push(f"measurement: {run_id}")


def line(fr, value: float, **over) -> dict:
    d = measurement_dict(
        run_id="run-001",
        chip="h100_sxm",
        provider="modal",
        workload_id=W1,
        value=value,
        freeze_id=fr.freeze_id,
        freeze_sha=fr.commit,
        order_witness="provider",
        provider_job={"provider": "modal", "job_id": "ap-123", "api": "x"},
    )
    d.update(over)
    return d


def settle_one(rows, run_id="run-001"):
    w = World()
    fr = w.freeze(T0)
    store_run(w, fr, rows(fr), run_id, T0 + s(120), T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, run_id)
    return res


def detail(res, name: str) -> str:
    return next(c.detail for c in res.checks if c.name == name)


def test_repeated_workload_line_fails_workload_env():
    """E5: an author reruns a workload in one run file and hopes the best line is kept."""
    res = settle_one(lambda fr: [line(fr, 1.0), line(fr, 1.1)])
    assert res.ok is False
    assert {c.name: c.ok for c in res.checks}["workload_env"] is False
    assert "2 times in the run file" in detail(res, "workload_env")


def test_run_id_that_differs_from_the_file_fails_workload_env():
    res = settle_one(lambda fr: [line(fr, 1.1, run_id="some-other-run")])
    assert res.ok is False
    assert "run_id 'some-other-run'" in detail(res, "workload_env")


def test_single_matching_line_still_passes():
    assert settle_one(lambda fr: [line(fr, 1.1)]).ok is True


# ------------------------------------------------------------ line 3: go-bar item 1


def test_self_witnessed_target_record_makes_the_report_say_fail():
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr, provider_start=None, end=T0 + s(600)
    )  # a rented chip, no provider file
    (res,) = settle_run(w.led, fr.freeze_id, "run-001")
    assert res.ok and res.order_witness == "self" and res.tier == "T1"
    assert res.order_proven is False
    md, js = _report(w)
    assert "go-bar item 1: FAIL (1 target records)" in md
    assert js["go_bar_item_1"]["unproven_target_records"] == 1


def test_provider_proven_record_has_order_proven_and_no_fail_line():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001")
    assert res.order_proven is True
    md, js = _report(w)
    assert "go-bar item 1" not in md
    assert js["go_bar_item_1"]["unproven_target_records"] == 0


def test_provider_gap_under_60_s_is_not_proven():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(30), end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001")
    assert res.order_proven is False and res.ok is False
    md, _js = _report(w)
    assert "go-bar item 1: FAIL (1 target records)" in md


def _report(w: World) -> tuple[str, dict]:
    mp, jp = write_report(w.led, "t", "t")
    return mp.read_text(), json.loads(jp.read_text())
