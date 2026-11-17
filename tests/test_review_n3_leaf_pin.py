"""Review N3 (leaf subjects are an append-only set) and the pinned-root / wrong-signer test."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import NameOID
from ledger_support import T0, FakeNet, no_socket  # noqa: F401
from tsa_fake import FakeTSA, trust_of

from chipcast.witness import (
    SIGSTORE_TRUST,
    TsaTrust,
    WitnessError,
    tsa_stamp,
    tsa_verify,
)

pytestmark = pytest.mark.usefixtures("no_socket")

# Every subject the production pin has ever held. Append to this list; never remove from it.
HISTORICAL_LEAF_SUBJECTS = {"CN=sigstore-tsa,O=sigstore.dev"}


def stamped(tsa: FakeTSA, tmp_path: Path, name: str = "m.json"):
    f = tmp_path / name
    f.write_bytes(b'{"x":1}\n')
    return f, tsa_stamp(FakeNet(tsa), f)


def test_rotation_keeps_old_tokens_valid(tmp_path):
    old, new = FakeTSA(now=T0, cn="tsa-2025"), FakeTSA(now=T0, cn="tsa-2026")
    f_old, tsr_old = stamped(old, tmp_path, "old.json")
    f_new, tsr_new = stamped(new, tmp_path, "new.json")
    v1 = TsaTrust(trust_of(old, new).root_fingerprints, frozenset({"CN=tsa-2025"}))
    v2 = TsaTrust(
        trust_of(old, new).root_fingerprints, frozenset({"CN=tsa-2025", "CN=tsa-2026"})
    )
    assert tsa_verify(f_old, tsr_old, old.chain_pem(), trust=v1) == T0
    with pytest.raises(
        WitnessError
    ):  # before the rotation is pinned, the new leaf fails
        tsa_verify(f_new, tsr_new, new.chain_pem(), trust=v1)
    # after the rotation both verify: the old token was not orphaned
    assert tsa_verify(f_old, tsr_old, old.chain_pem(), trust=v2) == T0
    assert tsa_verify(f_new, tsr_new, new.chain_pem(), trust=v2) == T0


def test_a_subject_outside_the_set_is_refused(tmp_path):
    tsa = FakeTSA(now=T0, cn="tsa-x")
    f, tsr = stamped(tsa, tmp_path)
    other = TsaTrust(
        trust_of(tsa).root_fingerprints, frozenset({"CN=a", "CN=b", "CN=c"})
    )
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, tsa.chain_pem(), trust=other)


def test_production_pin_is_append_only():
    assert HISTORICAL_LEAF_SUBJECTS <= SIGSTORE_TRUST.leaf_subjects


def test_trust_accepts_a_string_and_refuses_an_empty_set():
    assert TsaTrust(frozenset({"ab"}), "CN=one").leaf_subjects == {"CN=one"}
    with pytest.raises(ValueError):
        TsaTrust(frozenset({"ab"}), frozenset())


def _pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _forged_intermediate(evil: FakeTSA, honest: FakeTSA) -> x509.Certificate:
    """A cert signed by the attacker's key whose issuer name is the pinned root's name."""
    key = evil._root_key
    return (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "forged-ca")]))
        .issuer_name(honest.root.subject)
        .public_key(key.public_key())
        .serial_number(7)
        .not_valid_before(T0 - dt.timedelta(days=30))
        .not_valid_after(T0 + dt.timedelta(days=300))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )


@pytest.mark.parametrize(
    "variant",
    ["evil_leaf_evil_root", "evil_leaf_only", "pinned_root_only", "forged_ca"],
)
def test_pinned_root_with_a_wrong_signer_is_refused(tmp_path, variant):
    """The pinned root rides along, but the token was signed by someone else.

    The attacker uses the same leaf subject as the pin (the cheapest case) and a stamp
    five hours before the honest freeze.
    """
    honest = FakeTSA(now=T0)  # stands in for sigstore; its root is the pinned one
    evil = FakeTSA(now=T0 - dt.timedelta(hours=5), cn="test-tsa")
    assert evil.leaf.subject == honest.leaf.subject
    f, tsr = stamped(evil, tmp_path)
    chains = {
        "evil_leaf_evil_root": _pem(evil.leaf) + _pem(evil.root) + _pem(honest.root),
        "evil_leaf_only": _pem(evil.leaf) + _pem(honest.root),
        "pinned_root_only": _pem(honest.root),
        "forged_ca": _pem(evil.leaf)
        + _pem(_forged_intermediate(evil, honest))
        + _pem(honest.root),
    }
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, chains[variant], trust=honest.trust())
    # control: the honest TSA's own token verifies against the same pin
    f2, tsr2 = stamped(honest, tmp_path, "honest.json")
    assert tsa_verify(f2, tsr2, honest.chain_pem(), trust=honest.trust()) == T0
