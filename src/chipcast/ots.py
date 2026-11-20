"""OpenTimestamps proof state (offline) and `ots-upgrade` (issue #17, go-bar item 1).

A `.ots` file starts as a pending proof (calendar attestations only) and becomes a Bitcoin proof
after `ots upgrade`, once a block confirms it (hours to a day). Go-bar item 1 needs a confirmed
proof for every manifest in a headline.

`ots_state` reads a file with no network and no `ots` program, so the ledger gate can run it in
CI: it parses the whole timestamp tree (header, digest, operations, attestations, no trailing
bytes) and reads the attestations from it. It does NOT verify a Bitcoin attestation against a
block header: that needs a Bitcoin node or a block explorer (a network call). So an offline
read never says "confirmed": it says "attested (not verified against a block)". `ots verify`
does the verification and is run by the operator or by `check_ledger.py --ots-verify`
(review 20 Nov 2026, P1-1: a few appended bytes used to read as a confirmed proof).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from chipcast.ledger import Ledger
from chipcast.schema import sha256_hex
from chipcast.witness import NetIO, WitnessError, ots_upgrade

MAGIC = b"\x00OpenTimestamps\x00\x00Proof\x00\xbf\x89\xe2\xe8\x84\xe8\x92\x94"
BITCOIN_TAG = bytes.fromhex("0588960d73d71901")
PENDING_TAG = bytes.fromhex("83dfe30d2ef90c8e")
OP_SHA256 = 0x08


@dataclass(frozen=True)
class OtsTree:
    """A parsed timestamp tree. A node is the path of operations from the digest to it."""

    digest: bytes
    nodes: frozenset[tuple]  # every operation path, the root `()` included
    attestations: frozenset[tuple]  # (path, 8-byte tag, payload)


@dataclass(frozen=True)
class OtsState:
    # "confirmed" means: the proof CLAIMS a Bitcoin block. Offline it is never verified, so
    # `describe()` says "attested (not verified against a block)".
    status: str  # "confirmed", "pending" or "invalid"
    digest: str | None = None  # hex sha256 the proof commits to
    block_height: int | None = None
    detail: str = ""
    structured: bool = False  # parsed as a real timestamp tree (no trailing bytes)
    tree: OtsTree | None = field(default=None, compare=False, repr=False)

    def describe(self) -> str:
        if self.status == "confirmed":
            if self.structured:
                return (
                    "attested (not verified against a block): claims Bitcoin block "
                    f"{self.block_height}"
                )
            return (
                f"confirmed (Bitcoin block {self.block_height}) [unstructured file, not "
                "read as a timestamp tree, not verified against a block]"
            )
        return f"{self.status}" + (f": {self.detail}" if self.detail else "")


def _varuint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("truncated")
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, pos
        shift += 7


# ------------------------------------------------------------------ strict parser
# Format: python-opentimestamps `Timestamp.deserialize`. A timestamp is a list of items; every
# item but the last is preceded by 0xff. An item is 0x00 + an attestation (8-byte tag + a
# length-prefixed payload) or an operation tag (+ a length-prefixed argument for the binary
# operations append 0xf0 and prepend 0xf1) followed by the timestamp of the result.
ATT = 0x00
MORE = 0xFF
OP_APPEND, OP_PREPEND, OP_REVERSE, OP_HEXLIFY = 0xF0, 0xF1, 0xF2, 0xF3
OP_SHA1, OP_RIPEMD160, OP_KECCAK256 = 0x02, 0x03, 0x67
_UNARY = {OP_SHA1, OP_RIPEMD160, OP_SHA256, OP_KECCAK256, OP_REVERSE, OP_HEXLIFY}
_BINARY = {OP_APPEND, OP_PREPEND}
STRUCTURE_BYTES = frozenset({ATT, MORE} | _UNARY | _BINARY)
MAX_ARG = 4096
MAX_PAYLOAD = 8192
MAX_URI = 1000
MAX_DEPTH = 256
_URI_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_/:"
)


class OtsParseError(ValueError):
    """The bytes are not a well-formed OpenTimestamps proof."""


def _byte(data: bytes, pos: int) -> int:
    if pos >= len(data):
        raise OtsParseError("truncated proof")
    return data[pos]


def _varbytes(data: bytes, pos: int, limit: int, min_len: int = 0) -> tuple[bytes, int]:
    try:
        n, pos = _varuint(data, pos)
    except ValueError as e:
        raise OtsParseError("truncated proof") from e
    if n < min_len or n > limit:
        raise OtsParseError(f"bad length {n}")
    if pos + n > len(data):
        raise OtsParseError("truncated proof")
    return data[pos : pos + n], pos + n


def _apply(tag: int, arg: bytes, msg: bytes | None) -> bytes | None:
    """The message after one operation; None when the message is no longer known."""
    if msg is None:
        return None
    if tag == OP_APPEND:
        return msg + arg
    if tag == OP_PREPEND:
        return arg + msg
    if tag == OP_SHA256:
        return hashlib.sha256(msg).digest()
    if tag == OP_SHA1:
        return hashlib.sha1(msg).digest()
    if tag == OP_REVERSE:
        return msg[::-1]
    if tag == OP_HEXLIFY:
        return msg.hex().encode()
    if tag == OP_RIPEMD160:
        try:
            return hashlib.new("ripemd160", msg).digest()
        except ValueError:
            return None
    return None  # keccak256: not in hashlib


def _attestation(
    data: bytes, pos: int, path: tuple, msg: bytes | None, atts: set
) -> int:
    tag = data[pos : pos + 8]
    if len(tag) != 8:
        raise OtsParseError("truncated attestation tag")
    payload, pos = _varbytes(data, pos + 8, MAX_PAYLOAD)
    if tag == BITCOIN_TAG:
        try:
            _h, end = _varuint(payload, 0)
        except ValueError as e:
            raise OtsParseError("truncated Bitcoin attestation") from e
        if end != len(payload):
            raise OtsParseError("bytes after the Bitcoin block height")
        # the message at a block attestation is the block's merkle root: a hash that some
        # operation produced, never the file's own digest
        if not path:
            raise OtsParseError("Bitcoin attestation on the bare digest, no operations")
        if msg is not None and len(msg) != 32:
            raise OtsParseError("Bitcoin attestation is not on a 32-byte hash")
    elif tag == PENDING_TAG:
        try:
            uri, end = _varbytes(payload, 0, MAX_URI)
        except OtsParseError as e:
            raise OtsParseError(f"bad calendar URI: {e}") from e
        if end != len(payload):
            raise OtsParseError("bytes after the calendar URI")
        if not uri or any(chr(c) not in _URI_CHARS for c in uri):
            raise OtsParseError("calendar URI has characters outside the allowed set")
    item = (path, tag, payload)
    if item in atts:
        raise OtsParseError("the same attestation twice")
    atts.add(item)
    return pos


def _timestamp(
    data: bytes,
    pos: int,
    msg: bytes | None,
    path: tuple,
    nodes: set,
    atts: set,
) -> int:
    if len(path) > MAX_DEPTH:
        raise OtsParseError("operation chain too deep")
    nodes.add(path)
    seen_ops: set[tuple] = set()
    while True:
        tag = _byte(data, pos)
        pos += 1
        more = tag == MORE
        if more:
            tag = _byte(data, pos)
            pos += 1
        if tag == ATT:
            pos = _attestation(data, pos, path, msg, atts)
        elif tag in _UNARY or tag in _BINARY:
            arg = b""
            if tag in _BINARY:
                arg, pos = _varbytes(data, pos, MAX_ARG, min_len=1)
            op = (tag, arg)
            if op in seen_ops:
                raise OtsParseError("the same operation twice on one message")
            seen_ops.add(op)
            pos = _timestamp(
                data, pos, _apply(tag, arg, msg), path + (op,), nodes, atts
            )
        else:
            raise OtsParseError(f"unknown tag 0x{tag:02x}")
        if not more:
            return pos


def parse_proof(data: bytes) -> OtsTree:
    """Parse a `.ots` file strictly. Raises OtsParseError for anything that is not exactly one
    well-formed detached timestamp of a sha256 digest (trailing bytes included)."""
    if not data.startswith(MAGIC):
        raise OtsParseError("not an OpenTimestamps proof (bad header)")
    try:
        version, pos = _varuint(data, len(MAGIC))
    except ValueError as e:
        raise OtsParseError("truncated proof") from e
    if version != 1:
        raise OtsParseError(f"unsupported proof version {version}")
    if _byte(data, pos) != OP_SHA256:
        raise OtsParseError("proof does not commit to a sha256 digest")
    digest = data[pos + 1 : pos + 33]
    if len(digest) != 32:
        raise OtsParseError("truncated digest")
    nodes: set[tuple] = set()
    atts: set[tuple] = set()
    end = _timestamp(data, pos + 33, digest, (), nodes, atts)
    if end != len(data):
        raise OtsParseError(f"{len(data) - end} trailing byte(s) after the timestamp")
    return OtsTree(digest, frozenset(nodes), frozenset(atts))


def _state_from_tree(tree: OtsTree) -> OtsState:
    hexd = tree.digest.hex()
    heights = []
    pending = False
    for _path, tag, payload in tree.attestations:
        if tag == BITCOIN_TAG:
            heights.append(_varuint(payload, 0)[0])
        elif tag == PENDING_TAG:
            pending = True
    if heights:
        # one attestation per calendar may exist; the earliest block counts
        return OtsState("confirmed", hexd, min(heights), structured=True, tree=tree)
    if pending:
        return OtsState(
            "pending",
            hexd,
            detail="calendar attestation only",
            structured=True,
            tree=tree,
        )
    return OtsState("invalid", hexd, detail="no attestation in the proof")


def extension_problems(old: OtsTree, new: OtsTree) -> list[str]:
    """Why `new` is not a strict extension of `old` (empty list: it is).

    `ots upgrade` only adds branches: every operation path and every attestation of the old
    proof stays, except that a pending attestation may disappear when something deeper took its
    place (the calendar's answer). The new proof must add something.
    """
    if old.digest != new.digest:
        return ["the proof now commits to a different digest"]
    out = []
    if not old.nodes <= new.nodes:
        out.append("an operation path of the old proof is gone")
    for path, tag, payload in sorted(old.attestations):
        if (path, tag, payload) in new.attestations:
            continue
        if tag == PENDING_TAG:
            deeper = any(
                len(n) > len(path) and n[: len(path)] == path for n in new.nodes
            )
            other = any(p == path for p, _t, _x in new.attestations)
            if deeper or other:
                continue  # upgraded: the calendar's answer took its place
        out.append(f"an attestation of the old proof is gone ({tag.hex()})")
    if not out and not (new.nodes - old.nodes or new.attestations - old.attestations):
        out.append("the new proof adds nothing to the old one")
    return out


def ots_state(path: Path, *, allow_unstructured: bool = True) -> OtsState:
    """State of one `.ots` file, read offline."""
    try:
        return ots_state_bytes(path.read_bytes(), allow_unstructured=allow_unstructured)
    except OSError as e:
        return OtsState("invalid", detail=f"cannot read: {e}")


def ots_state_bytes(data: bytes, *, allow_unstructured: bool = True) -> OtsState:
    """State of the bytes of a `.ots` file, read offline.

    The file is parsed as a timestamp tree. A file that starts like a real proof (its first
    byte after the digest is a tag the format knows) and does not parse is invalid. One more
    shape is read by the older byte scan: header, digest, then an attestation tag with no
    structure bytes. No `ots` client writes that shape; the test helpers do. The command line
    gate refuses it (`allow_unstructured=False`); a Python caller keeps the old behaviour.
    """
    if not data.startswith(MAGIC):
        return OtsState("invalid", detail="not an OpenTimestamps proof (bad header)")
    try:
        tree = parse_proof(data)
    except OtsParseError as e:
        err = str(e)
    else:
        return _state_from_tree(tree)
    try:
        version, pos = _varuint(data, len(MAGIC))
        digest = data[pos + 1 : pos + 33]
        if version != 1 or data[pos] != OP_SHA256 or len(digest) != 32:
            return OtsState("invalid", detail=err)
    except (ValueError, IndexError):
        return OtsState("invalid", detail="truncated proof")
    hexd = digest.hex()
    body = data[pos + 33 :]
    if not body:
        return OtsState("invalid", hexd, detail="no attestation in the proof")
    if body[0] in STRUCTURE_BYTES or not allow_unstructured:
        return OtsState("invalid", hexd, detail=f"proof does not parse: {err}")
    heights: list[int] = []
    i = body.find(BITCOIN_TAG)
    while i >= 0:
        try:
            _length, p = _varuint(body, i + len(BITCOIN_TAG))
            h, _ = _varuint(body, p)
        except ValueError:
            return OtsState("invalid", hexd, detail="truncated Bitcoin attestation")
        heights.append(h)
        i = body.find(BITCOIN_TAG, i + len(BITCOIN_TAG))
    if heights:
        return OtsState("confirmed", hexd, min(heights))
    if PENDING_TAG in body:
        return OtsState("pending", hexd, detail="calendar attestation only")
    return OtsState("invalid", hexd, detail="no attestation in the proof")


def proof_matches(ots_path: Path, target: Path) -> bool:
    """The proof commits to the sha256 of `target`."""
    st = ots_state(ots_path)
    return st.digest is not None and st.digest == sha256_hex(target.read_bytes())


@dataclass
class UpgradeReport:
    confirmed_before: list[str] = field(default_factory=list)
    upgraded: list[str] = field(default_factory=list)
    still_pending: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    commit: str | None = None


def _ots_files(led: Ledger, freeze_id: str | None) -> list[Path]:
    out: list[Path] = []
    mdir = led.path("ledger", "manifests")
    if mdir.is_dir():
        out += sorted(mdir.glob("*.ots"))
    meas = led.path("ledger", "measurements")
    if meas.is_dir():
        out += sorted(meas.glob("*/*.ots"))
    if freeze_id is not None:
        out = [p for p in out if p.parent == mdir and p.stem == freeze_id]
    return out


def upgrade_pending(
    led: Ledger,
    net: NetIO,
    freeze_id: str | None = None,
    *,
    publish: bool = True,
) -> UpgradeReport:
    """Run `ots upgrade` on every pending proof, keep only proofs that stay valid, and store the
    upgraded files on the `ledger` branch (commit and fast-forward push).

    A proof that `ots upgrade` changed but that no longer commits to its own file's hash, or no
    longer reads as confirmed, is restored from git and listed under `failed`.
    """
    led.assert_on_ledger()
    rep = UpgradeReport()
    for p in _ots_files(led, freeze_id):
        rel = p.relative_to(led.root).as_posix()
        target = p.with_suffix(".json" if p.parent.name == "manifests" else ".jsonl")
        before = ots_state(p)
        if before.status == "confirmed":
            rep.confirmed_before.append(rel)
            continue
        if before.status == "invalid":
            rep.failed.append(f"{rel}: {before.detail}")
            continue
        old_bytes = p.read_bytes()
        try:
            complete = ots_upgrade(net, p)
        except WitnessError as e:
            rep.failed.append(f"{rel}: {e}")
            continue
        after = ots_state(p)
        if not complete or after.status != "confirmed":
            rep.still_pending.append(rel)
            continue
        if before.tree is not None:
            if after.tree is None:
                why = ["the upgraded file is not a real timestamp tree"]
            else:
                why = extension_problems(before.tree, after.tree)
            if why:
                p.write_bytes(old_bytes)
                rep.failed.append(
                    f"{rel}: upgraded proof is not an extension of the old one: {why[0]}"
                )
                continue
        if not target.is_file() or not proof_matches(p, target):
            led.git("checkout", "--", rel, check=False)
            rep.failed.append(f"{rel}: upgraded proof does not commit to {target.name}")
            continue
        rep.upgraded.append(rel)
    if publish and rep.upgraded:
        rep.commit = led.commit_and_push(
            f"ots-upgrade: {len(rep.upgraded)} proof(s) confirmed in Bitcoin"
        )
    return rep
