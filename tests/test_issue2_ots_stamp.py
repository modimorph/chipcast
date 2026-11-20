"""Issue #2: `chipcast ots-stamp` adds the OpenTimestamps proof a freeze logged as failed."""

from __future__ import annotations

import pytest
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.loop import LoopError, ots_stamp_manifest

pytestmark = pytest.mark.usefixtures("no_socket")


def frozen_without_ots() -> tuple[World, str]:
    w = World()
    w.net.ots_fails = True
    fr = w.freeze(T0)
    assert not fr.ots_ok
    assert not w.led.path("ledger", "manifests", f"{fr.freeze_id}.ots").exists()
    return w, fr.freeze_id


def test_a_manifest_without_a_proof_gets_one_as_a_new_file_and_it_is_pushed():
    w, fid = frozen_without_ots()
    w.net.ots_fails = False
    sha = ots_stamp_manifest(w.led, w.net, fid)
    assert sha and w.led.remote_head() == w.led.head()
    assert (
        w.led.path("ledger", "manifests", f"{fid}.ots").read_bytes() == b"OTS-PENDING"
    )


def test_an_existing_proof_is_never_touched():
    w = World()
    fr = w.freeze(T0)
    proof = w.led.path("ledger", "manifests", f"{fr.freeze_id}.ots")
    before, head = proof.read_bytes(), w.led.head()
    assert ots_stamp_manifest(w.led, w.net, fr.freeze_id) is None
    assert proof.read_bytes() == before and w.led.head() == head


def test_it_retries_a_flaky_calendar_and_then_gives_up_with_nothing_written():
    w, fid = frozen_without_ots()
    calls = []
    real = w.net.run

    def flaky(argv, cwd=None):
        if argv[:2] == ["ots", "stamp"]:
            calls.append(argv)
            w.net.ots_fails = len(calls) < 3  # the third call works
        return real(argv, cwd)

    w.net.run = flaky
    assert ots_stamp_manifest(w.led, w.net, fid, attempts=3)
    assert len(calls) == 3
    # a freeze whose calendars never answer: three tries, then an error and no new file
    w2, fid2 = frozen_without_ots()
    head = w2.led.head()
    with pytest.raises(LoopError, match="failed 2 times"):
        ots_stamp_manifest(w2.led, w2.net, fid2, attempts=2)
    assert w2.led.head() == head
    assert not w2.led.path("ledger", "manifests", f"{fid2}.ots").exists()


def test_an_unknown_freeze_is_a_clear_error():
    w = World()
    with pytest.raises(LoopError, match="manifest nofreeze not found"):
        ots_stamp_manifest(w.led, w.net, "nofreeze")
