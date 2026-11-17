"""Regression tests for review P0-1: the TSA trust anchor is pinned in code.

Each test here fails on 25dfb8a (any `*.pem` in the ledger was a trust anchor).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import pytest
from ledger_support import T0, FakeNet, World, no_socket  # noqa: F401
from tsa_fake import FakeTSA

from chipcast import witness
from chipcast.freeze import FreezeError
from chipcast.ledger import Ledger
from chipcast.settle import settle_run
from chipcast.witness import (
    SIGSTORE_TRUST,
    TSA_CHAIN_DIR,
    TsaTrust,
    WitnessError,
    archive_chain,
    cert_fingerprint,
    tsa_stamp,
    tsa_verify,
    verify_with_archive,
)

pytestmark = pytest.mark.usefixtures("no_socket")


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


@pytest.mark.parametrize("suffix", [".crt", ".pem"])
def test_e1_foreign_chain_in_the_archive_cannot_backdate_a_freeze(suffix):
    """The review's E1: measure first, predict later, stamp with an own CA, archive its chain."""
    w = World()
    start = T0
    fid = f"v0.h100_sxm.{(start + s(1000)):%Y%m%dT%H%M%S}"
    w.measure(
        SimpleNamespace(freeze_id=fid, commit="0" * 40),
        provider_start=start,
        end=start + s(300),
    )
    fr = w.freeze(start + s(1000))  # honest stamp: 1000 s AFTER the job started
    evil = FakeTSA(now=start - s(3600), cn="test-tsa")
    w.net.tsa = evil
    tsa_stamp(w.net, fr.manifest, out=fr.manifest.with_suffix(".tsr"))
    chain_dir = w.led.path(*TSA_CHAIN_DIR.split("/"))
    (chain_dir / f"sigstore-20261117-evil{suffix}").write_bytes(evil.chain_pem())

    (res,) = settle_run(w.led, fid, "run-001", publish=False)
    names = {c.name: c.ok for c in res.checks}
    assert names["manifest_tsa"] is False
    assert names["order"] is False
    assert res.t_freeze_tsa is None
    assert not res.ok


def test_a_chain_with_an_unpinned_root_never_verifies(tmp_path):
    evil = FakeTSA(now=T0)
    f = tmp_path / "m.json"
    f.write_bytes(b"{}\n")
    tsr = tsa_stamp(FakeNet(evil), f)
    # production default trust: the throwaway root is not pinned
    with pytest.raises(WitnessError, match="no pinned root"):
        tsa_verify(f, tsr, evil.chain_pem())
    d = tmp_path / "chain"
    d.mkdir()
    (d / "x.crt").write_bytes(evil.chain_pem())
    with pytest.raises(WitnessError):
        verify_with_archive(f, tsr, d)
    # and it verifies only when a test pins it explicitly
    assert tsa_verify(f, tsr, evil.chain_pem(), trust=evil.trust()) == T0


def test_an_unpinned_root_next_to_the_pinned_one_is_not_an_anchor(tmp_path):
    """A chain may carry extra self-signed certs. Only pinned ones count."""
    honest, evil = FakeTSA(now=T0), FakeTSA(now=T0)
    f = tmp_path / "m.json"
    f.write_bytes(b"{}\n")
    tsr = tsa_stamp(FakeNet(evil), f)  # stamped by the evil TSA
    mixed = evil.chain_pem() + honest.root.public_bytes(
        witness.serialization.Encoding.PEM
    )
    # trust pins the honest root only; the evil root rides along in the same file
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, mixed, trust=honest.trust())


def test_leaf_subject_is_pinned_too(tmp_path):
    tsa = FakeTSA(now=T0)
    f = tmp_path / "m.json"
    f.write_bytes(b"{}\n")
    tsr = tsa_stamp(FakeNet(tsa), f)
    wrong = TsaTrust(tsa.trust().root_fingerprints, "CN=someone-else")
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, tsa.chain_pem(), trust=wrong)


def test_archive_chain_refuses_a_fetched_chain_with_an_unpinned_root(tmp_path):
    net = FakeNet(FakeTSA(now=T0))
    d = tmp_path / "chain"
    with pytest.raises(WitnessError, match="no pinned root"):
        archive_chain(net, d)  # production pin
    assert not d.exists() or not list(d.iterdir())


def test_freeze_fails_when_the_server_serves_an_unpinned_chain():
    """Trust on first use is gone: a stranger's chain cannot be archived by a freeze."""
    w = World()
    w.led.tsa_trust = SIGSTORE_TRUST  # what production uses
    head = w.led.head()
    with pytest.raises(FreezeError, match="no stamp, no freeze"):
        w.freeze(T0)
    assert w.led.head() == head
    assert not list(w.led.path("ledger", "manifests").glob("*"))


def test_the_pin_is_in_code_and_production_paths_do_not_override_it():
    assert len(SIGSTORE_TRUST.root_fingerprints) == 1
    (fp,) = SIGSTORE_TRUST.root_fingerprints
    assert len(fp) == 64 and fp == fp.lower()
    assert SIGSTORE_TRUST.leaf_subjects == {"CN=sigstore-tsa,O=sigstore.dev"}
    assert Ledger(Path("/nonexistent")).tsa_trust is SIGSTORE_TRUST
    src = Path(witness.__file__).parent
    offenders = [
        p.name
        for p in src.glob("*.py")
        if "tsa_trust=" in p.read_text() and p.name not in {"ledger.py"}
    ]
    assert offenders == [], "only Ledger takes the test-only trust parameter"
    # a fake root has another fingerprint than the pinned one
    assert cert_fingerprint(FakeTSA(now=T0).root) != fp
