"""Regression tests for review P1-1: the provider start record is bound and stamped.

Each test fails on 25dfb8a (settle read any JSON file at witness/provider/<run>.json).
The Modal field names and the app-name binding stay open for S8 (see DECISIONS.md).
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.ledger import LedgerError
from chipcast.schema import sha256_hex
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def names(res):
    return {c.name: c.ok for c in res.checks}


def order_detail(res) -> str:
    return next(c.detail for c in res.checks if c.name == "order")


def edited_raw(w: World, created_at: dt.datetime) -> str:
    """The author rewrites the stored raw provider answer so the job looks late."""
    raw = w.led.path("ledger", "witness", "provider", "run-001.json")
    apps = json.loads(raw.read_text())
    apps[0]["Created at"] = created_at.isoformat()
    raw.write_text(json.dumps(apps))
    return raw.read_text()


def early_job_world() -> tuple[World, object]:
    """The job really started BEFORE the freeze (T0 - 600 s)."""
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 - s(600), end=T0 + s(600))
    return w, fr


def test_baseline_early_job_fails_order():
    w, fr = early_job_world()
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False


def test_editing_the_raw_record_after_its_stamp_is_caught():
    w, fr = early_job_world()
    edited_raw(w, T0 + s(300))  # now it claims "started after the freeze"
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False and not res.ok
    assert res.order_witness == "self"
    assert "not bound" in order_detail(res)
    assert res.provider_raw_sha256 is None


def test_a_raw_record_with_no_token_is_unbound():
    w, fr = early_job_world()
    edited_raw(w, T0 + s(300))
    w.led.path("ledger", "witness", "provider", "run-001.tsr").unlink()
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False and not res.ok
    assert "no TSA token" in order_detail(res)


def test_a_token_for_other_bytes_does_not_bind_the_record():
    """Stamp one file, then store a different file next to that token."""
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    raw = w.led.path("ledger", "witness", "provider", "run-001.json")
    raw.write_text(raw.read_text().replace("ap-123", "ap-evil"))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False


def test_settlement_stores_the_hash_of_the_stamped_raw_record():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    raw = w.led.path("ledger", "witness", "provider", "run-001.json")
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert res.ok and res.order_witness == "provider"
    assert res.provider_raw_sha256 == sha256_hex(raw.read_bytes())
    # the same hash is in the chained line
    row = json.loads(w.led.path("ledger", "settled.jsonl").read_text())
    assert row["provider_raw_sha256"] == res.provider_raw_sha256


def test_self_witnessed_settlement_has_no_provider_hash():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=None, end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert res.order_witness == "self" and res.provider_raw_sha256 is None


def test_settle_fetches_stores_and_stamps_a_missing_record():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), store_raw=False)
    raw = w.led.path("ledger", "witness", "provider", "run-001.json")
    assert not raw.exists()
    w.net.runs.clear()
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", net=w.net)
    assert w.net.runs == [["modal", "app", "list", "--json"]]
    assert raw.exists() and raw.with_suffix(".tsr").exists()
    assert res.ok and res.order_witness == "provider"
    assert res.t_start_provider == "2026-11-17T12:02:00Z"
    assert res.provider_raw_sha256 == sha256_hex(raw.read_bytes())
    # stored and pushed with the settlement
    assert w.led.remote_head() == w.led.head()
    assert w.led.git("ls-files", "ledger/witness/provider").count("run-001") == 2


def test_fetch_failure_stores_nothing_and_fails_order():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), store_raw=False)
    w.net.modal_apps = []  # the job is not in the provider's list
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", net=w.net, publish=False)
    assert names(res)["order"] is False and res.order_witness == "self"
    assert not w.led.path("ledger", "witness", "provider", "run-001.json").exists()
    assert not w.led.path("ledger", "witness", "provider", "run-001.tsr").exists()


def test_no_net_and_no_record_still_settles_as_self():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=None, end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert res.ok and res.order_witness == "self"


def test_a_record_stamped_before_its_own_start_time_is_forged():
    w = World()
    fr = w.freeze(T0)
    # the record claims the job began at T0+3000 but its token says T0+600
    w.measure(fr, provider_start=T0 + s(3000), end=T0 + s(600))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False
    assert "forged" in order_detail(res)


def test_a_token_without_a_raw_record_is_refused_by_the_ledger():
    w = World()
    with pytest.raises(LedgerError, match="needs the raw"):
        w.led.store_measurement("h100_sxm", "r9", b"a\n", b"t", None, b"tok")
