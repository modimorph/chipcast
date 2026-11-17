from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from ledger_support import World, no_socket, sh  # noqa: F401

from chipcast.ledger import (
    Ledger,
    LedgerError,
    append_chained,
    chain_hash,
    is_byte_prefix,
    verify_chain,
)
from chipcast.schema import GENESIS_SHA256, canonical_json, sha256_hex

pytestmark = pytest.mark.usefixtures("no_socket")


def fill(path: Path, n: int = 4) -> None:
    for i in range(n):
        append_chained(path, {"i": i, "note": f"row {i}"})


def test_chain_formula(tmp_path):
    p = tmp_path / "x.jsonl"
    row = append_chained(p, {"a": 1})
    expect = sha256_hex((GENESIS_SHA256 + canonical_json({"a": 1})).encode())
    assert row["sha256"] == expect == chain_hash(GENESIS_SHA256, {"a": 1})
    row2 = append_chained(p, {"a": 2})
    assert row2["prev_sha256"] == row["sha256"]
    assert verify_chain(p) == 2


def test_body_may_not_carry_chain_keys(tmp_path):
    with pytest.raises(LedgerError):
        append_chained(tmp_path / "x.jsonl", {"sha256": "x"})


def test_tampered_line_fails(tmp_path):
    p = tmp_path / "x.jsonl"
    fill(p)
    lines = p.read_text().split("\n")
    row = json.loads(lines[1])
    row["note"] = "edited"
    lines[1] = canonical_json(row)
    p.write_text("\n".join(lines))
    with pytest.raises(LedgerError, match="line 2.*tampered"):
        verify_chain(p)


def test_deleted_reordered_or_noncanonical_line_fails(tmp_path):
    p = tmp_path / "x.jsonl"
    fill(p)
    lines = p.read_text().split("\n")[:-1]
    cases = {
        "deleted": [lines[0], lines[2], lines[3]],
        "reordered": [lines[1], lines[0], lines[2], lines[3]],
        "spaced": [lines[0].replace(",", ", ", 1), *lines[1:]],
    }
    for name, ls in cases.items():
        q = tmp_path / f"{name}.jsonl"
        q.write_text("\n".join(ls) + "\n")
        with pytest.raises(LedgerError):
            verify_chain(q)
    nonl = tmp_path / "nonl.jsonl"
    nonl.write_text("\n".join(lines))
    with pytest.raises(LedgerError, match="newline"):
        verify_chain(nonl)


def test_byte_prefix_rule(tmp_path):
    p = tmp_path / "x.jsonl"
    fill(p, 2)
    old = p.read_bytes()
    append_chained(p, {"i": 9})
    assert is_byte_prefix(old, p.read_bytes())
    assert not is_byte_prefix(p.read_bytes(), old)
    assert not is_byte_prefix(old, old.replace(b"row 0", b"row X"))


def test_worktree_is_on_ledger_and_main_is_untouched():
    w = World()
    before = w.main_log()
    assert (w.repo / ".ledger" / "ledger" / ".keep").exists()
    assert sh(w.led.root, "git", "rev-parse", "--abbrev-ref", "HEAD") == "ledger"
    (w.led.path("ledger", "x.txt")).write_text("x")
    sha = w.led.commit_and_push("test: x")
    assert sha == w.led.remote_head()
    assert w.main_log() == before
    assert sh(w.repo, "git", "rev-parse", "--abbrev-ref", "HEAD") == "main"
    # the main worktree sees no change from the ledger commit
    assert sh(w.repo, "git", "status", "--porcelain") == ""


def test_open_twice_reuses_the_worktree():
    w = World()
    again = Ledger.open(w.repo)
    assert again.head() == w.led.head()


def test_commit_refused_when_worktree_is_not_on_ledger():
    w = World()
    sh(w.led.root, "git", "switch", "-q", "-c", "other")
    (w.led.path("ledger", "y.txt")).write_text("y")
    with pytest.raises(LedgerError, match="expected branch"):
        w.led.commit("must not happen")
    log = sh(w.repo, "git", "log", "other", "--format=%s")
    assert "must not happen" not in log


def test_open_from_remote_branch_only(tmp_path):
    """A fresh clone has no local `ledger` branch; open() builds it from origin/ledger."""
    w = World()
    clone = tmp_path / "clone"
    sh(tmp_path, "git", "clone", "-q", str(w.remote), str(clone))
    sh(clone, "git", "config", "user.name", "modimorph")
    sh(clone, "git", "config", "user.email", "t@example.invalid")
    led = Ledger.open(clone)
    assert led.path("ledger", ".keep").exists()


def test_push_is_fast_forward_only(tmp_path):
    w = World()
    other = tmp_path / "other"
    sh(tmp_path, "git", "clone", "-q", "-b", "ledger", str(w.remote), str(other))
    sh(other, "git", "config", "user.name", "modimorph")
    sh(other, "git", "config", "user.email", "t@example.invalid")
    (other / "ledger" / "theirs.txt").write_text("t")
    sh(other, "git", "add", "-A")
    sh(other, "git", "commit", "-q", "-m", "theirs")
    sh(other, "git", "push", "-q", "origin", "ledger")
    (w.led.path("ledger", "mine.txt")).write_text("m")
    with pytest.raises((LedgerError, subprocess.CalledProcessError)):
        w.led.commit_and_push("mine")
    # nothing was forced: the remote still has their commit as head
    assert "theirs" in sh(w.remote, "git", "log", "ledger", "--format=%s")


def test_store_measurement_never_overwrites():
    w = World()
    w.led.store_measurement("h100_sxm", "r1", b"a\n", b"t", b"{}")
    for rel in ("measurements/h100_sxm/r1.jsonl", "witness/provider/r1.json"):
        assert w.led.path("ledger", *rel.split("/")).exists()
    with pytest.raises(LedgerError, match="append-only"):
        w.led.store_measurement("h100_sxm", "r1", b"b\n", b"t", b"{}")


def test_unknown_chained_file_refused():
    w = World()
    with pytest.raises(LedgerError):
        w.led.append("random.jsonl", {"a": 1})
