"""OpenTimestamps proof state (offline) and `ots-upgrade` (issue #17, go-bar item 1).

A `.ots` file starts as a pending proof (calendar attestations only) and becomes a Bitcoin proof
after `ots upgrade`, once a block confirms it (hours to a day). Go-bar item 1 needs a confirmed
proof for every manifest in a headline.

`ots_state` reads a file with no network and no `ots` program, so the ledger gate can run it in
CI: it checks the magic header, reads the digest the proof commits to, and looks for a Bitcoin
block attestation. It does NOT verify the Bitcoin attestation against a block header: that needs
a Bitcoin node or a block explorer (a network call). `ots verify` does that and is run by the
operator or by `check_ledger.py --ots-verify`.
"""

from __future__ import annotations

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
class OtsState:
    status: str  # "confirmed", "pending" or "invalid"
    digest: str | None = None  # hex sha256 the proof commits to
    block_height: int | None = None
    detail: str = ""

    def describe(self) -> str:
        if self.status == "confirmed":
            return f"confirmed (Bitcoin block {self.block_height})"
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


def ots_state(path: Path) -> OtsState:
    """State of one `.ots` file, read offline."""
    try:
        return ots_state_bytes(path.read_bytes())
    except OSError as e:
        return OtsState("invalid", detail=f"cannot read: {e}")


def ots_state_bytes(data: bytes) -> OtsState:
    """State of the bytes of a `.ots` file, read offline."""
    if not data.startswith(MAGIC):
        return OtsState("invalid", detail="not an OpenTimestamps proof (bad header)")
    try:
        version, pos = _varuint(data, len(MAGIC))
        if version != 1:
            return OtsState("invalid", detail=f"unsupported proof version {version}")
        if data[pos] != OP_SHA256:
            return OtsState(
                "invalid", detail="proof does not commit to a sha256 digest"
            )
        digest = data[pos + 1 : pos + 33]
        if len(digest) != 32:
            return OtsState("invalid", detail="truncated digest")
    except (ValueError, IndexError):
        return OtsState("invalid", detail="truncated proof")
    hexd = digest.hex()
    body = data[pos + 33 :]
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
        # a proof may hold several attestations (one per calendar); the earliest block counts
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
        try:
            complete = ots_upgrade(net, p)
        except WitnessError as e:
            rep.failed.append(f"{rel}: {e}")
            continue
        after = ots_state(p)
        if not complete or after.status != "confirmed":
            rep.still_pending.append(rel)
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
