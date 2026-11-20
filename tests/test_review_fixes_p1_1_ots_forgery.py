"""Review 20 Nov 2026, P1-1: a forged OpenTimestamps proof must not read as confirmed, and a
real proof must not be replaced by anything but a strict extension of itself."""

from __future__ import annotations

from pathlib import Path

import check_ledger
import pytest
from ledger_support import FakeNet, no_socket  # noqa: F401
from test_issue17_check_ledger import (
    headline_world,
    manifest_digest,
    problems,
    put_proof,
    s,
)
from test_issue17_settle_guards import T0

from chipcast.ots import (
    BITCOIN_TAG,
    MAGIC,
    PENDING_TAG,
    OtsParseError,
    extension_problems,
    ots_state_bytes,
    parse_proof,
    upgrade_pending,
)
from chipcast.witness import CmdResult

pytestmark = pytest.mark.usefixtures("no_socket")

FIX = Path(__file__).parent / "fixtures" / "s13"
PENDING = (FIX / "manifest.ots").read_bytes()
CONFIRMED = (FIX / "manifest_confirmed.ots").read_bytes()
REL = "ledger/manifests/x.ots"


# ------------------------------------------------------------ a tiny proof builder


def varuint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def varbytes(b: bytes) -> bytes:
    return varuint(len(b)) + b


def head(digest: bytes) -> bytes:
    return MAGIC + b"\x01\x08" + digest


def att_bitcoin(h: int) -> bytes:
    return b"\x00" + BITCOIN_TAG + varbytes(varuint(h))


def att_pending(uri: bytes = b"https://a.example") -> bytes:
    return b"\x00" + PENDING_TAG + varbytes(varbytes(uri))


def sha(sub: bytes) -> bytes:
    return b"\x08" + sub


def append(arg: bytes, sub: bytes) -> bytes:
    return b"\xf0" + varbytes(arg) + sub


def prepend(arg: bytes, sub: bytes) -> bytes:
    return b"\xf1" + varbytes(arg) + sub


def items(*parts: bytes) -> bytes:
    return b"".join(b"\xff" + p for p in parts[:-1]) + parts[-1]


def pending_proof(d: bytes) -> bytes:
    return head(d) + append(b"nonce", sha(att_pending()))


def upgraded_proof(d: bytes, height: int = 900000) -> bytes:
    """The pending branch stays; a calendar branch to a block is added next to it."""
    return head(d) + append(
        b"nonce",
        sha(items(att_pending(), prepend(b"cal", sha(att_bitcoin(height))))),
    )


D = b"\x11" * 32


# ------------------------------------------------------------ the review's two repro cases


def test_appended_bitcoin_tag_does_not_read_as_confirmed():
    forged = PENDING + BITCOIN_TAG + bytes([1, 1])  # the review's `r_ots_forge.py`
    for allow in (True, False):
        st = ots_state_bytes(forged, allow_unstructured=allow)
        assert st.status == "invalid", st
        assert "trailing" in st.detail
    assert ots_replacement_problems(PENDING, forged)
    assert ots_replacement_problems(PENDING, forged, strict=True)


def ots_replacement_problems(old, new, **kw):
    return check_ledger.ots_replacement_problems(REL, old, new, **kw)


def test_a_garbage_proof_of_the_same_digest_cannot_replace_a_real_pending_one():
    garbage = PENDING[: len(MAGIC) + 34] + PENDING_TAG  # header + digest + a bare tag
    # v0.1.1: the legacy byte-scan reading is gone, so the garbage file is refused as not valid
    # (before: "the new file is not a real tree"); both calls give exactly the same refusal
    refused = [f"{REL}: an existing ledger file changed (the new proof is not valid)"]
    assert ots_replacement_problems(PENDING, garbage) == refused
    assert ots_replacement_problems(PENDING, garbage, strict=True) == refused


def test_the_real_upgrade_is_still_accepted():
    assert ots_replacement_problems(PENDING, CONFIRMED) == []
    assert ots_replacement_problems(PENDING, CONFIRMED, strict=True) == []
    # and the stored real proofs read as what they are
    assert ots_state_bytes(PENDING).structured
    st = ots_state_bytes(CONFIRMED)
    assert st.status == "confirmed" and st.structured and st.block_height == 976330


# ------------------------------------------------------------ honest label


def test_an_offline_read_never_says_confirmed():
    text = ots_state_bytes(CONFIRMED).describe()
    assert text.startswith("attested (not verified against a block)")
    assert "976330" in text and "confirmed" not in text


# ------------------------------------------------------------ the strict parser


def test_the_parser_reads_the_real_proofs_with_no_bytes_left_over():
    assert parse_proof(PENDING).digest.hex() == (
        "69cb64f009f6cd7e01c6024e6e4281a93731a44907b868b9e9df9f866ab1c139"
    )
    assert len(parse_proof(CONFIRMED).attestations) > len(
        parse_proof(PENDING).attestations
    )


@pytest.mark.parametrize(
    "data, why",
    [
        (pending_proof(D) + b"\x00", "trailing"),
        (pending_proof(D)[:-3], "truncated"),
        (head(D) + att_bitcoin(5), "no operations"),  # on the bare digest
        (head(D) + append(b"n", att_bitcoin(5)), "32-byte"),  # not a hash
        (head(D) + sha(att_bitcoin(5)) + b"\x01", "trailing"),
        (
            head(D) + sha(b"\x00" + BITCOIN_TAG + varbytes(varuint(5) + b"\x00")),
            "after",
        ),
        (head(D) + sha(att_pending(b"https://a b")), "characters"),
        (head(D) + b"\x07", "unknown tag"),
        (head(D) + append(b"", sha(att_bitcoin(5))), "bad length"),
        (head(D) + sha(items(att_pending(), att_pending())), "twice"),
    ],
)
def test_malformed_proofs_are_rejected(data, why):
    with pytest.raises(OtsParseError, match=why):
        parse_proof(data)
    assert ots_state_bytes(data, allow_unstructured=False).status == "invalid"


def test_a_well_formed_proof_to_a_block_reads_as_attested_not_confirmed():
    st = ots_state_bytes(head(D) + sha(att_bitcoin(900000)))
    assert (st.status, st.structured, st.block_height) == ("confirmed", True, 900000)
    assert "not verified against a block" in st.describe()


# ------------------------------------------------------------ strict extension


def test_extension_rules():
    pend, up = pending_proof(D), upgraded_proof(D)
    assert ots_replacement_problems(pend, up, strict=True) == []
    # the calendar answer may take the pending attestation's place
    replaced = head(D) + append(
        b"nonce", sha(prepend(b"cal", sha(att_bitcoin(900000))))
    )
    assert ots_replacement_problems(pend, replaced) == []
    # a different branch (the old operation path is gone)
    other = head(D) + append(b"other", sha(att_bitcoin(1)))
    assert "not a strict extension" in ots_replacement_problems(pend, other)[0]
    # nothing added
    assert "adds nothing" in extension_problems(parse_proof(pend), parse_proof(pend))[0]
    # a proof of another digest
    assert (
        "different digest"
        in ots_replacement_problems(pend, upgraded_proof(b"\x22" * 32))[0]
    )
    # a confirmed proof never changes
    assert (
        "must not change" in ots_replacement_problems(up, upgraded_proof(D, 900001))[0]
    )


# ------------------------------------------------------------ in the gate


def test_the_gate_replacement_check_runs_on_a_real_ledger_checkout():
    w, fr = headline_world()
    d = manifest_digest(w, fr.freeze_id)
    put_proof(w, fr.freeze_id, pending_proof(d))
    prev = w.led.head()
    put_proof(w, fr.freeze_id, upgraded_proof(d), commit=False)
    assert problems(w, prev=prev, strict_ots=True) == []
    forged = pending_proof(d) + BITCOIN_TAG + bytes([1, 1])
    put_proof(w, fr.freeze_id, forged, commit=False)
    got = problems(w, prev=prev, strict_ots=True)
    assert any("not valid" in p for p in got), got
    put_proof(
        w, fr.freeze_id, head(d) + append(b"other", sha(att_bitcoin(1))), commit=False
    )
    got = problems(w, prev=prev, strict_ots=True)
    assert any("strict extension" in p for p in got), got


def test_a_forged_proof_does_not_satisfy_a_headline_manifest_in_the_gate():
    w, fr = headline_world()
    d = manifest_digest(w, fr.freeze_id)
    forged = pending_proof(d) + BITCOIN_TAG + bytes([1, 1])
    put_proof(w, fr.freeze_id, forged, commit=False)
    got = problems(w, now=T0 + s(9 * 86400), strict_ots=True)
    assert any("proof is not valid" in p for p in got), got


def legacy_proof(
    digest: bytes, *, confirmed: bool = False, height: int = 912345
) -> bytes:
    """The legacy shape the test helper used to build: header, digest, then an attestation tag
    with no structure bytes. No `ots` client writes it."""
    head = MAGIC + b"\x01\x08" + digest
    if confirmed:
        h = varuint(height)
        return head + BITCOIN_TAG + bytes([len(h)]) + h
    return head + PENDING_TAG + b"\x1f\x1e" + b"https://example.invalid"


def test_the_command_line_refuses_an_unstructured_proof_file():
    w, fr = headline_world()
    d = manifest_digest(w, fr.freeze_id)
    put_proof(w, fr.freeze_id, legacy_proof(d, confirmed=True), commit=False)
    # v0.1.1: a Python caller refuses it too (before: `problems(...) == []`, the old reading)
    got = problems(w, now=T0 + s(86400))
    assert any("proof is not valid" in p for p in got), got
    got = problems(w, now=T0 + s(86400), strict_ots=True)
    assert any("proof is not valid" in p for p in got), got


def test_main_passes_strict_ots(monkeypatch):
    seen = {}

    def fake(root, **kw):
        seen.update(kw)
        return []

    monkeypatch.setattr(check_ledger, "check_ledger", fake)
    assert check_ledger.main(["--root", "."]) == 0
    assert seen["strict_ots"] is True


def test_a_headline_proof_gets_a_not_checked_note_until_ots_verify_ran():
    w, fr = headline_world()
    d = manifest_digest(w, fr.freeze_id)
    put_proof(w, fr.freeze_id, head(d) + sha(att_bitcoin(900000)), commit=False)
    notes: list[str] = []
    assert problems(w, now=T0 + s(86400), notes=notes, strict_ots=True) == []
    assert any("attested (not verified against a block)" in n for n in notes)
    assert any("claimed by the file, not checked" in n for n in notes)
    assert not any("confirmed (" in n for n in notes)


# ------------------------------------------------------------ ots-upgrade keeps the guard


class WritesNet(FakeNet):
    def __init__(self, tsa, data_for) -> None:
        super().__init__(tsa)
        self.data_for = data_for

    def run(self, argv, cwd=None):
        if argv[:2] == ["ots", "upgrade"]:
            from pathlib import Path as P

            P(argv[2]).write_bytes(self.data_for)
            return CmdResult(0, "Success! Timestamp complete", "")
        return super().run(argv, cwd)


def _upgrade_world():
    w, fr = headline_world()
    d = manifest_digest(w, fr.freeze_id)
    put_proof(w, fr.freeze_id, pending_proof(d))
    w.led.push()
    return w, fr, d


def test_ots_upgrade_restores_a_proof_that_is_not_an_extension():
    w, fr, d = _upgrade_world()
    rel = f"ledger/manifests/{fr.freeze_id}.ots"
    before = w.led.path(*rel.split("/")).read_bytes()
    bad = head(d) + append(b"other", sha(att_bitcoin(1)))
    rep = upgrade_pending(w.led, WritesNet(w.tsa, bad))
    assert rep.upgraded == [] and len(rep.failed) == 1 and rep.commit is None
    assert "extension" in rep.failed[0]
    assert w.led.path(*rel.split("/")).read_bytes() == before


def test_ots_upgrade_accepts_a_real_extension():
    w, _fr, d = _upgrade_world()
    rep = upgrade_pending(w.led, WritesNet(w.tsa, upgraded_proof(d)))
    assert len(rep.upgraded) == 1 and rep.failed == []
