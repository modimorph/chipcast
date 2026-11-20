"""Append-only ledger: hash-chained JSONL plus the `ledger` branch worktree (v3 S4).

Two parts:

* Pure chain helpers. `sha256 = sha256(prev_sha256 + canonical_json(body))`.
* `Ledger`: reads and writes the orphan `ledger` branch through a git worktree at
  `<repo>/.ledger/`. It refuses to commit unless that worktree is on `ledger`, so it can
  never commit on `main` or `build/*`. Pushes are plain fast-forward pushes (no force).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from chipcast.schema import GENESIS_SHA256, canonical_json, sha256_hex
from chipcast.witness import SIGSTORE_TRUST, TsaTrust

BRANCH = "ledger"
WORKTREE_DIR = ".ledger"

# The repo's git hooks are shared by all worktrees and read `.pre-commit-config.yaml` from
# the worktree root. The orphan `ledger` branch has none, so without this file every ledger
# commit fails. Same gitleaks hook as `main` (go-bar 13: both branches are scanned).
PRECOMMIT_CONFIG_NAME = ".pre-commit-config.yaml"
GITLEAKS_CONFIG_NAME = ".gitleaks.toml"
# A push trigger reads the workflow file from the PUSHED branch, so `ledger.yml` must also sit
# on `ledger` or it never runs (found on the first real ledger push, S13). The file is only the
# trigger: it checks out `main` and runs main's `check_ledger.py`.
LEDGER_WORKFLOW = ".github/workflows/ledger.yml"
LEDGER_PRECOMMIT_CONFIG = """\
# Written by chipcast on the first ledger commit. Local hooks only (no download).
repos:
  - repo: local
    hooks:
      - id: gitleaks
        name: gitleaks v8.30.1 (staged)
        language: system
        entry: sh -c 'gitleaks version | grep -qx 8.30.1 || { echo "need gitleaks 8.30.1"; exit 1; }; exec gitleaks git --pre-commit --staged --redact --no-banner --verbose'
        pass_filenames: false
        always_run: true
"""


CHAINED_FILES = ("settled.jsonl", "runs.jsonl", "spend.jsonl", "abstentions.jsonl")


class LedgerError(Exception):
    pass


# ---------------------------------------------------------------- hash chain


def chain_hash(prev_sha256: str, body: dict[str, Any]) -> str:
    return sha256_hex((prev_sha256 + canonical_json(body)).encode("utf-8"))


def read_lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.split("\n") if line]


def last_sha(path: Path) -> str:
    rows = read_lines(path)
    return rows[-1]["sha256"] if rows else GENESIS_SHA256


def append_chained(path: Path, body: dict[str, Any]) -> dict[str, Any]:
    """Append one chained line. `body` must not carry prev_sha256 or sha256."""
    if "prev_sha256" in body or "sha256" in body:
        raise LedgerError("body must not contain prev_sha256 or sha256")
    prev = last_sha(path)
    row = {**body, "prev_sha256": prev, "sha256": chain_hash(prev, body)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(canonical_json(row) + "\n")
    return row


def verify_chain(path: Path) -> int:
    """Check every line: canonical bytes, prev link, and hash. Returns the line count."""
    if not path.exists():
        return 0
    text = path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        raise LedgerError(f"{path.name}: missing final newline")
    prev = GENESIS_SHA256
    n = 0
    for n, line in enumerate(text.split("\n")[:-1], start=1):
        try:
            row = json.loads(line)
        except ValueError as e:
            raise LedgerError(f"{path.name} line {n}: not JSON") from e
        if canonical_json(row) != line:
            raise LedgerError(f"{path.name} line {n}: not in canonical form")
        sha = row.pop("sha256", None)
        row_prev = row.pop("prev_sha256", None)
        if row_prev != prev:
            raise LedgerError(
                f"{path.name} line {n}: prev_sha256 does not match line {n - 1}"
            )
        if sha != chain_hash(prev, row):
            raise LedgerError(
                f"{path.name} line {n}: hash does not match the body (tampered)"
            )
        prev = sha
    return n


def show_at(repo: Path, ref: str, path: str) -> str:
    """`git show <ref>:<path>` in `repo` (read only). A missing ref or path is a LedgerError.

    This module and `witness.py` are the only ones allowed to run a subprocess (see the
    test `test_only_witness_py_touches_the_network`), so other code reads git through here.
    """
    p = subprocess.run(
        ["git", "show", f"{ref}:{path}"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        raise LedgerError(
            f"cannot read {path} at {ref}: {p.stderr.strip() or 'git failed'}"
        )
    return p.stdout


def head_bytes(repo: Path, rel: str) -> bytes | None:
    """The bytes of `rel` at HEAD of the git work tree `repo`, or None when HEAD has no such file."""
    p = subprocess.run(
        ["git", "-C", str(repo), "show", f"HEAD:{rel}"],
        capture_output=True,
        check=False,
    )
    return p.stdout if p.returncode == 0 else None


def is_byte_prefix(old: bytes, new: bytes) -> bool:
    """The append-only rule between an old and a new copy of a file."""
    return new.startswith(old)


# ---------------------------------------------------------------- the ledger branch


class Ledger:
    def __init__(
        self,
        repo: Path,
        remote: str = "origin",
        *,
        tsa_trust: TsaTrust = SIGSTORE_TRUST,
    ) -> None:
        """`tsa_trust` is a test-only parameter (tests inject a throwaway TSA root).

        Production code never passes it, and nothing in the ledger folder can change it.
        """
        self.repo = Path(repo).resolve()
        self.root = self.repo / WORKTREE_DIR
        self.remote = remote
        self.tsa_trust = tsa_trust
        self._fetched: set[str] = set()  # chained files whose remote copy was fetched

    # -- setup
    @classmethod
    def open(
        cls,
        repo: Path,
        remote: str = "origin",
        *,
        tsa_trust: TsaTrust = SIGSTORE_TRUST,
    ) -> Ledger:
        led = cls(repo, remote, tsa_trust=tsa_trust)
        led.ensure_worktree()
        return led

    def _git(self, args: list[str], cwd: Path, check: bool = True) -> str:
        p = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            env=os.environ.copy(),
        )
        if check and p.returncode != 0:
            raise LedgerError(
                f"git {' '.join(args)} failed: {p.stderr.strip() or p.stdout.strip()}"
            )
        return p.stdout.strip()

    def git(self, *args: str, check: bool = True) -> str:
        """Run git inside the ledger worktree (never in the main worktree)."""
        return self._git(list(args), self.root, check)

    def ensure_worktree(self) -> None:
        if (self.root / ".git").exists():
            self.assert_on_ledger()
            return
        local = self._git(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{BRANCH}"],
            self.repo,
            check=False,
        )
        if local:
            self._git(["worktree", "add", WORKTREE_DIR, BRANCH], self.repo)
        else:
            remote_ref = f"refs/remotes/{self.remote}/{BRANCH}"
            if not self._git(
                ["rev-parse", "--verify", "--quiet", remote_ref], self.repo, check=False
            ):
                raise LedgerError(f"no local or remote `{BRANCH}` branch to open")
            self._git(
                [
                    "worktree",
                    "add",
                    "-b",
                    BRANCH,
                    WORKTREE_DIR,
                    f"{self.remote}/{BRANCH}",
                ],
                self.repo,
            )
        self.assert_on_ledger()

    def assert_on_ledger(self) -> None:
        """Hard guard: nothing in this class writes unless the worktree is on `ledger`."""
        top = Path(self.git("rev-parse", "--show-toplevel")).resolve()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        if top != self.root.resolve() or branch != BRANCH:
            raise LedgerError(
                f"{self.root} is on {branch!r} at {top}, expected branch {BRANCH!r}"
            )

    # -- paths
    def path(self, *parts: str) -> Path:
        """A path inside the worktree, e.g. `led.path("ledger", "settled.jsonl")`."""
        return self.root.joinpath(*parts)

    # -- git state
    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def remote_head(self) -> str | None:
        out = self.git("ls-remote", self.remote, f"refs/heads/{BRANCH}")
        return out.split()[0] if out else None

    def fetch(self) -> None:
        self.git("fetch", self.remote, BRANCH)

    def commit_for_path(self, rel: str) -> str | None:
        """The commit that first added `rel` on this branch."""
        out = self.git("log", "--diff-filter=A", "--format=%H", "--", rel)
        lines = out.split()
        return lines[-1] if lines else None

    def is_ancestor(self, commit: str, of: str) -> bool:
        p = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, of],
            cwd=self.root,
            capture_output=True,
            check=False,
        )
        return p.returncode == 0

    # -- writes
    def ensure_scan_config(self) -> None:
        """Make the repo's pre-commit hook work in the ledger worktree (review P1-5).

        Writes the gitleaks hook config, and copies the repo's `.gitleaks.toml` (the Modal
        and door-key rules) when the worktree has none. Existing files are never changed.
        """
        self.assert_on_ledger()
        cfg = self.path(PRECOMMIT_CONFIG_NAME)
        if not cfg.exists():
            cfg.write_text(LEDGER_PRECOMMIT_CONFIG, encoding="utf-8", newline="\n")
        toml = self.path(GITLEAKS_CONFIG_NAME)
        src = self.repo / GITLEAKS_CONFIG_NAME
        if not toml.exists() and src.is_file():
            toml.write_bytes(src.read_bytes())
        wf_src = self.repo / LEDGER_WORKFLOW
        wf = self.path(*LEDGER_WORKFLOW.split("/"))
        if not wf.exists() and wf_src.is_file():
            wf.parent.mkdir(parents=True, exist_ok=True)
            wf.write_bytes(wf_src.read_bytes())

    def sync_workflow(self) -> str | None:
        """Make the `ledger` branch's `ledger.yml` equal to main's, in a commit of that file only.

        A push trigger reads the workflow from the pushed branch, so a change to main's
        `ledger.yml` (a new step) has no effect on ledger pushes until this copy is updated.
        `ensure_scan_config` never overwrites an existing copy; this is the explicit update.
        Returns the pushed commit, or None when the copy already matches (or main has none).
        Refuses to run when the worktree has other changes, so nothing else is committed.
        """
        self.assert_on_ledger()
        src = self.repo / LEDGER_WORKFLOW
        if not src.is_file():
            return None
        wf = self.path(*LEDGER_WORKFLOW.split("/"))
        if wf.exists() and wf.read_bytes() == src.read_bytes():
            return None
        if self.git("status", "--porcelain"):
            raise LedgerError(
                "the ledger worktree has uncommitted changes; commit or reset them first"
            )
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_bytes(src.read_bytes())
        self.git("add", "--", LEDGER_WORKFLOW)
        self.git("commit", "-q", "-m", "ledger: sync ledger.yml from main")
        return self.push()

    def reset_worktree(self, paths: list[Path]) -> None:
        """Undo a failed commit: unstage everything and delete the files a step wrote."""
        self.assert_on_ledger()
        self.git("reset", "-q", check=False)
        for f in paths:
            f.unlink(missing_ok=True)

    def commit(self, message: str) -> str | None:
        """Stage everything in the ledger worktree and commit. None when nothing changed."""
        self.assert_on_ledger()
        self.ensure_scan_config()
        self.git("add", "-A")
        if not self.git("status", "--porcelain"):
            return None
        self.git("commit", "-q", "-m", message)
        return self.head()

    def push(self) -> str:
        """Fast-forward push of `ledger`, then confirm with ls-remote. Never forces."""
        self.assert_on_ledger()
        self.git("push", self.remote, f"{BRANCH}:{BRANCH}")
        local, remote = self.head(), self.remote_head()
        if local != remote:
            raise LedgerError(
                f"after push, origin/{BRANCH} is {remote}, local is {local}"
            )
        return local

    def commit_and_push(self, message: str) -> str | None:
        sha = self.commit(message)
        if sha is None:
            return None
        return self.push()

    # -- chained files
    def remote_copy(self, rel: str) -> bytes | None:
        """Bytes of `rel` on the remote-tracking `ledger` ref, or None (no ref, or not there)."""
        ref = f"refs/remotes/{self.remote}/{BRANCH}"
        if not self.git("rev-parse", "--verify", "--quiet", ref, check=False):
            return None
        p = subprocess.run(
            ["git", "show", f"{ref}:{rel}"],
            cwd=self.root,
            capture_output=True,
            check=False,
        )
        return p.stdout if p.returncode == 0 else None

    def check_append(self, name: str, *, fetch: bool = True) -> None:
        """Refuse to append to a chained file that is not intact (issue #17, review S3-S5 P2-1).

        Two checks, both before any write: (1) `verify_chain` over the local file; (2) the
        remote copy (`origin/ledger:ledger/<name>`) must be a byte prefix of the local file, so
        a file that was rewritten with a still-valid chain is caught too. The remote copy is
        fetched once per file per `Ledger` object (`fetch=False` skips it). A fetch that fails
        (offline) is not an error here: the last known remote-tracking ref is used, and the
        push at the end of the step fails anyway when the remote cannot be reached.
        Raises `LedgerError` and writes nothing.
        """
        if name not in CHAINED_FILES:
            raise LedgerError(f"unknown ledger file {name!r}")
        self.assert_on_ledger()
        path = self.path("ledger", name)
        try:
            verify_chain(path)
        except LedgerError as e:
            raise LedgerError(
                f"refusing to append to {name}: the local file is not an intact hash chain "
                f"({e}). Nothing was written."
            ) from e
        fetch_failed = ""
        if fetch and name not in self._fetched:
            p = subprocess.run(
                [
                    "git",
                    "fetch",
                    self.remote,
                    f"+refs/heads/{BRANCH}:refs/remotes/{self.remote}/{BRANCH}",
                ],
                cwd=self.root,
                capture_output=True,
                text=True,
                check=False,
            )
            self._fetched.add(name)
            if p.returncode != 0:
                fetch_failed = (p.stderr.strip().splitlines() or ["git fetch failed"])[
                    -1
                ]
                print(
                    f"warning: could not fetch {self.remote}/{BRANCH} ({fetch_failed}); "
                    "the prefix check uses the last known remote copy, which may be old",
                    file=sys.stderr,
                )
        remote = self.remote_copy(f"ledger/{name}")
        if remote is None and not self.git(
            "rev-parse",
            "--verify",
            "--quiet",
            f"refs/remotes/{self.remote}/{BRANCH}",
            check=False,
        ):
            # No remote-tracking ref: nothing to compare with. That is fine for a ledger that was
            # never pushed, but not when the remote already has a `ledger` branch (review P2-1).
            ls = subprocess.run(
                ["git", "ls-remote", "--heads", self.remote, BRANCH],
                cwd=self.root,
                capture_output=True,
                text=True,
                check=False,
            )
            if ls.returncode == 0 and ls.stdout.strip():
                raise LedgerError(
                    f"refusing to append to {name}: {self.remote} has a `{BRANCH}` branch but "
                    f"there is no local remote-tracking ref to compare with"
                    + (f" (fetch failed: {fetch_failed})" if fetch_failed else "")
                    + ". Run `git fetch` first. Nothing was written."
                )
        if remote is not None:
            local = path.read_bytes() if path.exists() else b""
            if not is_byte_prefix(remote, local):
                raise LedgerError(
                    f"refusing to append to {name}: {self.remote}/{BRANCH}:ledger/{name} is not a "
                    "byte prefix of the local file (rewritten, truncated, or behind the remote). "
                    "Nothing was written."
                )

    def append(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        """Append to a chained file under `ledger/` (settled, runs, spend, abstentions).

        Runs `check_append` first: the chain must verify and the remote copy must be a prefix.
        """
        self.check_append(name)
        return append_chained(self.path("ledger", name), body)

    def store_measurement(
        self,
        chip: str,
        run_id: str,
        jsonl: bytes,
        tsr: bytes,
        provider_raw: bytes | None = None,
        provider_raw_tsr: bytes | None = None,
    ) -> list[str]:
        """Write a measurement file, its stamp and (if any) the raw provider answer.

        The raw provider answer should come with its own RFC 3161 token
        (`provider_raw_tsr`). `settle_run` treats a raw answer with no valid token as
        unbound and refuses it as proof of the start time.
        """
        if provider_raw is None and provider_raw_tsr is not None:
            raise LedgerError("a provider TSA token needs the raw provider answer")
        rels = [
            f"ledger/measurements/{chip}/{run_id}.jsonl",
            f"ledger/measurements/{chip}/{run_id}.tsr",
        ]
        data = [jsonl, tsr]
        if provider_raw is not None:
            rels.append(f"ledger/witness/provider/{run_id}.json")
            data.append(provider_raw)
            if provider_raw_tsr is not None:
                rels.append(f"ledger/witness/provider/{run_id}.tsr")
                data.append(provider_raw_tsr)
        for rel in rels:
            if self.path(rel).exists():
                raise LedgerError(f"{rel} already exists; the ledger is append-only")
        for rel, blob in zip(rels, data, strict=True):
            target = self.path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob)
        return rels
