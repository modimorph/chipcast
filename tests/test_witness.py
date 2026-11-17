from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import pytest
from ledger_support import T0, FakeNet, no_socket  # noqa: F401
from tsa_fake import FakeTSA, trust_of

from chipcast import witness
from chipcast.witness import (
    ProviderTimeUnavailable,
    WitnessError,
    archive_chain,
    ots_stamp,
    ots_upgrade,
    parse_provider_start,
    provider_start,
    tsa_stamp,
    tsa_verify,
    verify_with_archive,
)

pytestmark = pytest.mark.usefixtures("no_socket")


@pytest.fixture
def net() -> FakeNet:
    return FakeNet(FakeTSA(now=T0))


@pytest.fixture
def f(tmp_path: Path) -> Path:
    p = tmp_path / "m.json"
    p.write_bytes(b'{"manifest":1}\n')
    return p


def test_stamp_and_verify_roundtrip(net, f):
    tsr = tsa_stamp(net, f)
    assert tsr.name == "m.tsr"
    t = tsa_verify(f, tsr, net.tsa.chain_pem(), trust=net.tsa.trust())
    assert t == T0
    assert net.posts == [witness.SIGSTORE_TSA_URL]


def test_verify_follows_the_tsa_clock(net, f):
    net.tsa.set_time(T0 + dt.timedelta(hours=5))
    assert tsa_verify(
        f, tsa_stamp(net, f), net.tsa.chain_pem(), trust=net.tsa.trust()
    ) == T0 + dt.timedelta(hours=5)


def test_verify_fails_when_file_changes(net, f):
    tsr = tsa_stamp(net, f)
    f.write_bytes(b'{"manifest":2}\n')
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, net.tsa.chain_pem(), trust=net.tsa.trust())


def test_verify_fails_with_another_chain(net, f):
    tsr = tsa_stamp(net, f)
    other = FakeTSA(now=T0)
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, other.chain_pem(), trust=net.tsa.trust())


def test_verify_fails_on_garbled_token(net, f):
    tsr = tsa_stamp(net, f)
    raw = bytearray(tsr.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    tsr.write_bytes(bytes(raw))
    with pytest.raises(WitnessError):
        tsa_verify(f, tsr, net.tsa.chain_pem(), trust=net.tsa.trust())


def test_stamp_refuses_bad_answers(net, f):
    net.tsa_fails = True
    with pytest.raises(WitnessError):
        tsa_stamp(net, f)
    assert not f.with_suffix(".tsr").exists()


def test_stamp_refuses_token_for_other_data(net, f, tmp_path):
    class Wrong(FakeNet):
        def http_post(self, url, data, content_type):
            from rfc3161_client import HashAlgorithm, TimestampRequestBuilder

            other = (
                TimestampRequestBuilder()
                .data(b"other")
                .hash_algorithm(HashAlgorithm.SHA256)
            )
            return self.tsa.respond(other.build().as_bytes())

    with pytest.raises(WitnessError, match="different hash|nonce"):
        tsa_stamp(Wrong(net.tsa), f)


def test_archive_chain_once_per_change(net, tmp_path):
    d = tmp_path / "chain"
    t1 = net.tsa.trust()
    first, new1, _ = archive_chain(net, d, today=dt.date(2026, 11, 17), trust=t1)
    again, new2, _ = archive_chain(net, d, today=dt.date(2026, 11, 18), trust=t1)
    assert new1 and not new2 and first == again
    assert first.name == "sigstore-20261117.crt"
    net.tsa = FakeTSA(now=T0)  # a new chain
    t2 = trust_of(net.tsa)
    third, new3, _ = archive_chain(net, d, today=dt.date(2026, 11, 17), trust=t2)
    assert new3 and third != first and third.name.startswith("sigstore-20261117-")
    assert len(list(d.glob("*.crt"))) == 2


def test_verify_with_archive_picks_the_right_chain(net, f, tmp_path):
    d = tmp_path / "chain"
    old = FakeTSA(now=T0)
    net.tsa = old
    new = FakeTSA(now=T0 + dt.timedelta(minutes=1))
    trust = trust_of(old, new)
    archive_chain(net, d, today=dt.date(2026, 1, 1), trust=trust)
    net.tsa = new
    archive_chain(net, d, today=dt.date(2026, 6, 1), trust=trust)
    tsr = tsa_stamp(net, f)
    assert verify_with_archive(f, tsr, d, trust=trust) == T0 + dt.timedelta(minutes=1)
    with pytest.raises(WitnessError, match="no archived"):
        verify_with_archive(f, tsr, tmp_path / "empty", trust=trust)


def test_ots_stamp_renames_and_failure_raises(net, f):
    out = ots_stamp(net, f, f.with_suffix(".ots"))
    assert out.name == "m.ots" and out.exists()
    assert not (f.parent / "m.json.ots").exists()
    net.ots_fails = True
    f2 = f.parent / "n.json"
    f2.write_bytes(b"x")
    with pytest.raises(WitnessError):
        ots_stamp(net, f2)


def test_ots_upgrade_reports_pending(net, tmp_path):
    p = tmp_path / "a.ots"
    p.write_bytes(b"x")
    assert ots_upgrade(net, p) is False


APPS = json.dumps(
    [
        {"App ID": "ap-1", "Created at": "2026-11-17T13:00:00+00:00"},
        {"App ID": "ap-2", "Created at": "2026-11-17T16:00:00+03:00"},
        {"App ID": "ap-3", "Created at": "2026-11-17 13:00:00"},
        {"App ID": "ap-4"},
    ]
)


def test_provider_time_parsing():
    assert parse_provider_start("modal", "ap-1", APPS) == dt.datetime(
        2026, 11, 17, 13, 0, tzinfo=dt.UTC
    )
    # an offset is converted to UTC
    assert parse_provider_start("modal", "ap-2", APPS) == dt.datetime(
        2026, 11, 17, 13, 0, tzinfo=dt.UTC
    )
    for bad_id in ("ap-3", "ap-4", "ap-9"):  # no zone, no time field, unknown app
        with pytest.raises(ProviderTimeUnavailable):
            parse_provider_start("modal", bad_id, APPS)
    with pytest.raises(ProviderTimeUnavailable):
        parse_provider_start("modal", "ap-1", "not json")
    with pytest.raises(ProviderTimeUnavailable):
        parse_provider_start("runpod", "x", APPS)


def test_provider_start_goes_through_the_net(net):
    net.modal_apps = json.loads(APPS)
    rec = provider_start(net, "modal", "ap-1")
    assert rec.start == dt.datetime(2026, 11, 17, 13, 0, tzinfo=dt.UTC)
    assert json.loads(rec.raw)[0]["App ID"] == "ap-1"
    assert net.runs == [witness.MODAL_LIST_ARGV]
    with pytest.raises(ProviderTimeUnavailable):
        provider_start(net, "pc4090", "x")


def test_only_witness_py_touches_the_network():
    """One network interface: no other module imports a network or subprocess library."""
    src = Path(witness.__file__).parent
    pat = re.compile(
        r"^\s*(import|from)\s+(urllib|socket|http|requests|httpx|subprocess)\b",
        re.MULTILINE,
    )
    offenders = {
        p.name: pat.findall(p.read_text())
        for p in src.rglob("*.py")
        if p.name not in {"witness.py", "ledger.py"} and pat.search(p.read_text())
    }
    assert offenders == {}
