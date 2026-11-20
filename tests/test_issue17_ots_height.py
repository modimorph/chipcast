"""Issue #17: a proof with several Bitcoin attestations reports the earliest block."""

from __future__ import annotations

from chipcast.ots import BITCOIN_TAG, MAGIC, ots_state_bytes


def varuint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def attestation(height: int) -> bytes:
    h = varuint(height)
    return BITCOIN_TAG + bytes([len(h)]) + h


def test_earliest_block_height_wins():
    data = (
        MAGIC + b"\x01\x08" + b"\x07" * 32 + attestation(976355) + attestation(976331)
    )
    st = ots_state_bytes(data)
    assert (st.status, st.block_height) == ("confirmed", 976331)
    assert "Bitcoin block 976331" in st.describe()


def test_real_s13_proof_after_ots_upgrade_is_confirmed_and_matches_its_manifest():
    """The proof as stored on origin/ledger after `chipcast ots-upgrade` (20 Nov 2026)."""
    from pathlib import Path

    from chipcast.ots import ots_state, proof_matches

    fix = Path(__file__).parent / "fixtures" / "s13"
    st = ots_state(fix / "manifest_confirmed.ots")
    assert (st.status, st.block_height) == ("confirmed", 976330)
    assert proof_matches(fix / "manifest_confirmed.ots", fix / "manifest.json")
