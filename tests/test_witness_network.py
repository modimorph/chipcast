"""Real sigstore TSA smoke test. Outside `make gate`: run with `pytest -m network`.

Only a sha256 of a throwaway file leaves the machine (approved under S0 f).
"""

from __future__ import annotations

import datetime as dt

import pytest

from chipcast import witness
from chipcast.witness import archive_chain, tsa_stamp, tsa_verify


@pytest.mark.network
def test_sigstore_smoke(tmp_path):
    p = tmp_path / "smoke.txt"
    p.write_bytes(
        b"chipcast smoke test " + dt.datetime.now(dt.UTC).isoformat().encode()
    )
    net = witness.RealNet()
    tsr = tsa_stamp(net, p)
    _, _, chain = archive_chain(net, tmp_path / "chain")
    gen = tsa_verify(p, tsr, chain)
    assert abs((dt.datetime.now(dt.UTC) - gen).total_seconds()) < 300
    print("sigstore genTime:", gen.isoformat())
