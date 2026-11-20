"""Issue #17 (v0.1.1): the library call itself refuses the legacy `.ots` shape.

The legacy shape is: header, digest, then an attestation tag with no structure bytes. No `ots`
client writes it. Until v0.1.1 `ots_state` and `ots_state_bytes` read it by default and only the
command line refused it. Now every caller refuses it, whatever it passes for `allow_unstructured`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from chipcast import ots
from chipcast.ots import (
    BITCOIN_TAG,
    MAGIC,
    PENDING_TAG,
    ots_state,
    ots_state_bytes,
    parse_proof,
)

D = b"\x44" * 32
HEAD = MAGIC + b"\x01\x08" + D


def varuint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


LEGACY_CONFIRMED = HEAD + BITCOIN_TAG + bytes([len(varuint(912345))]) + varuint(912345)
LEGACY_PENDING = HEAD + PENDING_TAG + b"\x1f\x1e" + b"https://example.invalid"
REAL_CONFIRMED = (
    HEAD + b"\x08\x00" + BITCOIN_TAG + bytes([len(varuint(912345))]) + varuint(912345)
)
REAL_PENDING = (
    HEAD + b"\x08\x00" + PENDING_TAG + b"\x18\x17" + b"https://example.invalid"
)


@pytest.mark.parametrize("data", [LEGACY_CONFIRMED, LEGACY_PENDING], ids=["btc", "cal"])
@pytest.mark.parametrize("allow", [None, True, False], ids=["default", "true", "false"])
def test_the_library_call_refuses_the_legacy_shape(data, allow):
    kw = {} if allow is None else {"allow_unstructured": allow}
    st = ots_state_bytes(data, **kw)
    assert st.status == "invalid"
    assert st.detail.startswith("proof does not parse")
    assert st.digest == D.hex()
    assert st.block_height is None


def test_ots_state_on_a_file_refuses_it_by_default(tmp_path: Path):
    p = tmp_path / "x.ots"
    p.write_bytes(LEGACY_CONFIRMED)
    assert ots_state(p).status == "invalid"
    assert ots_state(p, allow_unstructured=True).status == "invalid"


def test_the_real_shape_of_the_same_facts_is_read():
    with pytest.raises(ots.OtsParseError):
        parse_proof(LEGACY_CONFIRMED)
    st = ots_state_bytes(REAL_CONFIRMED)
    assert (st.status, st.block_height, st.structured) == ("confirmed", 912345, True)
    assert "attested (not verified against a block)" in st.describe()
    assert "confirmed (Bitcoin block" not in st.describe()
    assert ots_state_bytes(REAL_PENDING).status == "pending"


def test_no_unstructured_path_is_left_in_the_module():
    src = Path(ots.__file__).read_text(encoding="utf-8")
    assert "STRUCTURE_BYTES" not in src
    assert "[unstructured file" not in src
    assert "body.find(BITCOIN_TAG)" not in src


def test_the_ledger_gate_refuses_a_legacy_replacement_without_the_strict_flag():
    import check_ledger

    rel = "ledger/manifests/x.ots"
    got = check_ledger.ots_replacement_problems(rel, REAL_PENDING, LEGACY_CONFIRMED)
    assert got == [
        f"{rel}: an existing ledger file changed (the new proof is not valid)"
    ]
    got = check_ledger.ots_replacement_problems(
        rel, REAL_PENDING, LEGACY_CONFIRMED, strict=True
    )
    assert got == [
        f"{rel}: an existing ledger file changed (the new proof is not valid)"
    ]
