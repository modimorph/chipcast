from __future__ import annotations

import datetime as dt
import json

import pytest
from ledger_support import T0, World, no_socket, sh  # noqa: F401

from chipcast.freeze import FreezeError, assert_frozen
from chipcast.schema import GENESIS_SHA256, Manifest, Prediction, sha256_hex
from chipcast.witness import SIGSTORE_TSA_URL, tsa_verify

pytestmark = pytest.mark.usefixtures("no_socket")


def test_freeze_writes_manifest_stamp_and_pushes():
    w = World()
    main_before = w.main_log()
    parent = w.led.head()
    preds = w.preds(workloads=("gemm_bf16.4096x4096x4096", "gemm_bf16.8192x8192x8192"))
    fr = w.freeze(T0, preds, calibration=["gemm_bf16.1024x1024x1024"])

    assert fr.freeze_id == "v0.h100_sxm.20261117T120000"
    assert fr.t_freeze_tsa == T0
    m = Manifest.model_validate_json(fr.manifest.read_text())
    assert m.git_parent == parent
    assert m.prev_manifest_sha256 == GENESIS_SHA256
    assert sorted(m.pred_ids) == sorted(p.pred_id for p in preds)
    assert m.calibration_points == ["gemm_bf16.1024x1024x1024"]
    (entry,) = m.files
    pred_file = w.led.path(*entry.path.split("/"))
    assert (
        entry.path
        == "ledger/predictions/2026-11/v0.h100_sxm.20261117T120000.spec_roofline.json"
    )
    assert sha256_hex(pred_file.read_bytes()) == entry.sha256
    assert [
        Prediction.model_validate(d).pred_id for d in json.loads(pred_file.read_text())
    ] == [p.pred_id for p in preds]

    # token, second witness and the archived chain sit next to the manifest
    tsr = fr.manifest.with_suffix(".tsr")
    assert tsr.exists() and fr.manifest.with_suffix(".ots").exists() and fr.ots_ok
    chain = w.led.path("ledger", "witness", "tsa-chain")
    (pem,) = list(chain.glob("*.crt"))
    assert tsa_verify(fr.manifest, tsr, pem.read_bytes(), trust=w.tsa.trust()) == T0

    # on origin, confirmed; main untouched; one network door
    assert w.led.remote_head() == fr.commit == w.led.head()
    assert w.main_log() == main_before
    assert w.net.posts == [SIGSTORE_TSA_URL]
    assert w.net.runs[0][:2] == ["ots", "stamp"]
    assert assert_frozen(w.led, fr.freeze_id) == T0


def test_second_freeze_chains_to_the_first_manifest():
    w = World()
    a = w.freeze(T0)
    b = w.freeze(T0 + dt.timedelta(hours=1), w.preds(chip="b200"), chip="b200")
    mb = Manifest.model_validate_json(b.manifest.read_text())
    assert mb.prev_manifest_sha256 == sha256_hex(a.manifest.read_bytes())
    assert mb.git_parent == a.commit
    # the chain archive is not duplicated when the chain did not change
    assert len(list(w.led.path("ledger", "witness", "tsa-chain").glob("*.crt"))) == 1


def test_no_stamp_means_no_freeze():
    w = World()
    head = w.led.head()
    w.net.tsa_fails = True
    with pytest.raises(FreezeError, match="no stamp, no freeze"):
        w.freeze(T0)
    assert w.led.head() == head and w.led.remote_head() == head
    assert sh(w.led.root, "git", "status", "--porcelain") == ""
    assert not list(w.led.path("ledger", "manifests").glob("*"))
    assert not list(w.led.path("ledger", "predictions").rglob("*.json"))


def test_ots_failure_is_logged_not_fatal(caplog):
    w = World()
    w.net.ots_fails = True
    with caplog.at_level("WARNING", logger="chipcast.freeze"):
        fr = w.freeze(T0)
    assert fr.ots_ok is False
    assert not fr.manifest.with_suffix(".ots").exists()
    assert w.led.remote_head() == fr.commit
    assert "OpenTimestamps stamp failed" in caplog.text


def test_calibration_points_stay_out_of_the_test_set():
    w = World()
    with pytest.raises(FreezeError, match="calibration point"):
        w.freeze(T0, calibration=["gemm_bf16.4096x4096x4096"])


def test_input_checks():
    w = World()
    p = w.preds()[0]
    with pytest.raises(FreezeError, match="nothing"):
        w.freeze(T0, [])
    with pytest.raises(FreezeError, match="duplicate"):
        w.freeze(T0, [p, p])
    with pytest.raises(FreezeError, match="is for v0/h100_sxm"):
        w.freeze(T0, [p], chip="b200")


def test_a_frozen_file_is_never_overwritten():
    w = World()
    w.freeze(T0)
    with pytest.raises(FreezeError, match="append-only"):
        w.freeze(T0)  # same second = same freeze_id = same files
    assert sh(w.led.root, "git", "status", "--porcelain") == ""


def test_assert_frozen_fails_when_not_on_origin():
    w = World()
    before = w.led.head()
    fr = w.freeze(T0)
    sh(w.remote, "git", "update-ref", "refs/heads/ledger", before)
    with pytest.raises(FreezeError, match="not on origin"):
        assert_frozen(w.led, fr.freeze_id)


def test_assert_frozen_fails_on_bad_token():
    w = World()
    fr = w.freeze(T0)
    fr.manifest.write_bytes(fr.manifest.read_bytes() + b" ")
    with pytest.raises(FreezeError, match="does not verify"):
        assert_frozen(w.led, fr.freeze_id)
