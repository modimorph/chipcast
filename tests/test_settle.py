from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest
from conftest import prediction_dict
from ledger_support import T0, World, no_socket, sh  # noqa: F401
from tsa_fake import FakeTSA

from chipcast.ledger import LedgerError, verify_chain
from chipcast.schema import Settlement, make_prediction
from chipcast.settle import SettleError, observed_instr_match, settle_run, unsettled
from chipcast.witness import tsa_stamp

pytestmark = pytest.mark.usefixtures("no_socket")

W = "gemm_bf16.4096x4096x4096"


def s(seconds: float) -> dt.timedelta:
    return dt.timedelta(seconds=seconds)


def names(res: Settlement) -> dict[str, bool]:
    return {c.name: c.ok for c in res.checks}


def good_world(**measure_kw) -> tuple[World, SimpleNamespace]:
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), **measure_kw)
    return w, fr


def test_happy_path_rented_chip():
    w, fr = good_world()
    (res,) = settle_run(w.led, fr.freeze_id, "run-001")
    assert res.ok and all(names(res).values())
    assert [c.name for c in res.checks] == [
        "prediction_hashes",
        "manifest_tsa",
        "order",
        "measurement_tsa",
        "workload_env",
        "bookkeeping_ancestry",
    ]
    assert res.order_witness == "provider"
    assert res.tier == "T1"
    assert res.t_freeze_tsa == "2026-11-17T12:00:00Z"
    assert res.t_start_provider == "2026-11-17T12:02:00Z"
    assert res.t_end_tsa == "2026-11-17T12:10:00Z"
    assert res.signed_pct_error == pytest.approx((1.0 - 1.1) / 1.1 * 100)
    assert res.abs_pct_error == pytest.approx(9.0909, abs=1e-3)
    assert res.in_interval and res.held_out
    # one chained line on origin
    path = w.led.path("ledger", "settled.jsonl")
    assert verify_chain(path) == 1
    assert w.led.remote_head() == w.led.head()
    assert (
        sh(w.remote, "git", "show", "ledger:ledger/settled.jsonl")
        == path.read_text().strip()
    )


def test_settle_twice_does_not_duplicate_and_unsettled_lists_the_rest():
    w = World()
    preds = w.preds(workloads=(W, "gemm_bf16.8192x8192x8192"))
    fr = w.freeze(T0, preds)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    assert len(settle_run(w.led, fr.freeze_id, "run-001")) == 1
    assert settle_run(w.led, fr.freeze_id, "run-001") == []
    left = unsettled(w.led, fr.freeze_id)
    assert left == [p.pred_id for p in preds if p.workload_id != W]


@pytest.mark.parametrize(
    ("freeze_offset", "end_offset", "also_fails"),
    [
        (1000, 300, {"measurement_tsa"}),  # prediction made after the measurement ended
        (-30, 300, set()),  # stamped, but inside the 60 s skew window before start
        (100, 300, set()),  # stamped after the provider started the job
    ],
)
def test_backdated_commit_fails_at_the_order_check(
    monkeypatch, freeze_offset, end_offset, also_fails
):
    """v3 S4 backdating test: measurement first, prediction later, commit dates lie."""
    w = World()
    start = T0
    freeze_at = start + s(freeze_offset)
    fid = f"v0.h100_sxm.{freeze_at:%Y%m%dT%H%M%S}"
    # 1. the measurement run (provider says it started at `start`)
    w.measure(
        SimpleNamespace(freeze_id=fid, commit="0" * 40),
        provider_start=start,
        end=start + s(end_offset),
    )
    # 2. the prediction is written afterwards, with its commit dates set to before the run
    fake = (start - s(3600)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    monkeypatch.setenv("GIT_COMMITTER_DATE", fake)
    monkeypatch.setenv("GIT_AUTHOR_DATE", fake)
    fr = w.freeze(freeze_at)
    assert fr.freeze_id == fid
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    monkeypatch.delenv("GIT_AUTHOR_DATE")
    commit_date = sh(w.led.root, "git", "log", "-1", "--format=%cI", fr.commit)
    assert commit_date.startswith(
        fake[:19]
    )  # git history says "before the measurement"

    (res,) = settle_run(w.led, fid, "run-001", publish=False)
    assert not res.ok
    n = names(res)
    first_failed = next(c.name for c in res.checks if not c.ok)
    assert first_failed == "order"
    assert n["bookkeeping_ancestry"] is True  # git ancestry cannot see the lie
    assert n["prediction_hashes"] and n["manifest_tsa"] and n["workload_env"]
    assert {k for k, v in n.items() if not v} == {"order"} | also_fails


def test_order_needs_more_than_the_skew():
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr, provider_start=T0 + s(60), end=T0 + s(600)
    )  # exactly 60 s: not enough
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False
    w2 = World()
    fr2 = w2.freeze(T0)
    w2.measure(fr2, provider_start=T0 + s(61), end=T0 + s(600))
    (res2,) = settle_run(w2.led, fr2.freeze_id, "run-001", publish=False)
    assert names(res2)["order"] is True


def test_edited_prediction_fails_check_1():
    w, fr = good_world()
    pred_file = next(w.led.path("ledger", "predictions").rglob("*.json"))
    rows = json.loads(pred_file.read_text())
    rows[0]["point"] = 1.05  # nudged after the freeze
    pred_file.write_text(json.dumps(rows))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert not res.ok
    detail = next(c.detail for c in res.checks if c.name == "prediction_hashes")
    assert "sha256 differs" in detail and "pred_id does not match" in detail


def test_unparseable_prediction_file_stops_settle():
    w, fr = good_world()
    next(w.led.path("ledger", "predictions").rglob("*.json")).write_text("{broken")
    with pytest.raises(SettleError, match="cannot be parsed"):
        settle_run(w.led, fr.freeze_id, "run-001", publish=False)


def test_tampered_settlement_line_fails_chain_verification():
    w, fr = good_world()
    settle_run(w.led, fr.freeze_id, "run-001")
    path = w.led.path("ledger", "settled.jsonl")
    path.write_text(path.read_text().replace('"abs_pct_error":9', '"abs_pct_error":1'))
    assert 'abs_pct_error":1' in path.read_text()
    with pytest.raises(LedgerError, match="tampered"):
        verify_chain(path)


def test_tampered_measurement_fails_its_stamp():
    w, fr = good_world()
    mfile = w.led.path("ledger", "measurements", "h100_sxm", "run-001.jsonl")
    mfile.write_text(mfile.read_text().replace('"value":1.1', '"value":1.0'))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["measurement_tsa"] is False and not res.ok
    assert res.t_end_tsa is None


def test_manifest_token_from_an_unknown_tsa_fails():
    w, fr = good_world()
    stranger = FakeTSA(now=T0)
    w.net.tsa = stranger  # same file, stamped by a TSA whose chain was never archived
    tsa_stamp(w.net, fr.manifest, out=fr.manifest.with_suffix(".tsr"))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    n = names(res)
    assert n["manifest_tsa"] is False and n["order"] is False


def test_pc4090_is_self_witnessed_tier_t0():
    w = World()
    fr = w.freeze(T0, w.preds(chip="rtx4090"), chip="rtx4090")
    w.measure(
        fr, chip="rtx4090", provider="pc4090", provider_start=None, end=T0 + s(600)
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001")
    assert res.ok and res.order_witness == "self" and res.tier == "T0"
    assert res.t_start_provider is None
    order = next(c for c in res.checks if c.name == "order")
    assert "T0 calibration" in order.detail


def test_rented_chip_without_provider_time_settles_as_self():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=None, end=T0 + s(600))  # honest: declares self
    (res,) = settle_run(w.led, fr.freeze_id, "run-001")
    assert res.ok and res.order_witness == "self"
    assert "not eligible for go-bar item 1" in next(
        c.detail for c in res.checks if c.name == "order"
    )


def test_claimed_provider_witness_without_a_record_fails():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=None, end=T0 + s(600), claimed="provider")
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False and res.order_witness == "self"


def test_provider_record_with_a_self_claim_fails():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(300), end=T0 + s(600), claimed="self")
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["order"] is False


def test_measurement_of_another_freeze_fails_check_5():
    w = World()
    fr = w.freeze(T0)
    w.measure(
        SimpleNamespace(freeze_id="v0.h100_sxm.20200101T000000", commit="0" * 40),
        provider_start=T0 + s(120),
        end=T0 + s(600),
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["workload_env"] is False
    assert "belongs to freeze" in next(
        c.detail for c in res.checks if c.name == "workload_env"
    )


def test_missing_env_field_fails_check_5(monkeypatch):
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    # rewrite the stored measurement without `cublas` and re-stamp it (a sloppy runner)
    mfile = w.led.path("ledger", "measurements", "h100_sxm", "run-001.jsonl")
    row = json.loads(mfile.read_text())
    del row["env"]["cublas"]
    from chipcast.schema import canonical_json

    mfile.write_text(canonical_json(row) + "\n")
    w.tsa.set_time(T0 + s(600))
    tsa_stamp(w.net, mfile, out=mfile.with_suffix(".tsr"))
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert names(res)["workload_env"] is False
    assert "cublas" in next(c.detail for c in res.checks if c.name == "workload_env")


def test_precondition_violation_for_rough_prior():
    w = World()
    eff = make_prediction(
        prediction_dict(
            predictor={"name": "eff_transfer", "version": "x", "tier": "rough_prior"},
            slice="in",
            instr_match="same",
            precondition_reasons=[],
            inputs={
                "src_card": "a",
                "dst_card": "b",
                "history_cutoff_utc": "2026-11-17T10:00:00Z",
                "expected_instr_class": "mma_sync",
            },
        )
    )
    fr = w.freeze(T0, [eff])
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))  # kernels are wgmma
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert res.instr_match_observed == "differs" and res.precondition_violated
    assert res.ok  # a violated precondition stays in the ledger as a valid record


def test_observed_instr_match_rules():
    assert observed_instr_match(["wgmma"], "wgmma") == "same"
    assert observed_instr_match(["wgmma", "mma_sync"], "wgmma") == "differs"
    assert observed_instr_match(["wgmma", "unknown"], "wgmma") == "unknown"
    assert observed_instr_match([], "wgmma") == "unknown"
    assert observed_instr_match(["wgmma"], None) == "unknown"


def test_settle_never_commits_outside_ledger():
    w, fr = good_world()
    before = w.main_log()
    settle_run(w.led, fr.freeze_id, "run-001")
    assert w.main_log() == before
    assert sh(w.led.root, "git", "rev-parse", "--abbrev-ref", "HEAD") == "ledger"
