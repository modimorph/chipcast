"""Shared helpers for the gates (v3 S10). Gates are plain Python; they read git, never write it.

Every gate has `check(ctx) -> list[str]` (an empty list means pass) and a `main()`.
`gates/run_gates.py` runs them all; `make gate` calls it.

Build-phase rule (the owner, 17 Nov 2026; DECISIONS.md "S10 build-phase behavior"): until the tag
`v0.1.0` exists on origin, direct pushes to `main` edit protected paths on purpose. A gate that
would fail on such an edit still FAILS by default. Only the explicit flag `--build-phase`
downgrades the finding to an `ALLOWED (build phase)` line, and only while `git ls-remote --tags
origin v0.1.0` succeeds and prints nothing. If origin cannot be reached, the flag does nothing.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUTHOR_NAME = "modimorph"
AUTHOR_EMAIL = "101812544+modimorph@users.noreply.github.com"
RELEASE_TAG = "v0.1.0"
ZERO_SHA = "0" * 40


class GateError(Exception):
    """The gate itself could not run (bad base ref, no git). Treated as a failure."""


def git(root: Path, *args: str, check: bool = True, text: bool = True) -> str:
    p = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=text,
        check=False,
    )
    if check and p.returncode != 0:
        err = p.stderr if text else p.stderr.decode("utf-8", "replace")
        raise GateError(f"git {' '.join(args)} failed: {err.strip()}")
    return p.stdout


def git_bytes(root: Path, *args: str) -> bytes:
    p = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    if p.returncode != 0:
        raise GateError(f"git {' '.join(args)} failed: {p.stderr.decode().strip()}")
    return p.stdout


@dataclass
class Ctx:
    root: Path = ROOT
    base: str = "origin/main"
    head: str = "HEAD"
    build_phase_flag: bool = False
    history: bool = False  # secrets: scan the full history (CI), not only base..HEAD
    online: bool = False  # acceptance: fetch URLs
    _cache: dict = field(default_factory=dict)

    def merge_base(self) -> str:
        if "mb" not in self._cache:
            if self.base == ZERO_SHA or not self.base:
                self._cache["mb"] = ""
            else:
                self._cache["mb"] = git(
                    self.root, "merge-base", self.base, self.head, check=False
                ).strip()
                if not self._cache["mb"]:
                    # base is not an ancestor-related ref (for example a rewritten branch)
                    verify = git(
                        self.root,
                        "rev-parse",
                        "--verify",
                        "--quiet",
                        self.base,
                        check=False,
                    ).strip()
                    if not verify:
                        raise GateError(f"base ref {self.base!r} does not exist")
                    self._cache["mb"] = verify
        return self._cache["mb"]

    def show_base(self, path: str) -> bytes | None:
        """Content of `path` at the merge base, or None if absent there."""
        mb = self.merge_base()
        if not mb:
            return None
        p = subprocess.run(
            ["git", "show", f"{mb}:{path}"],
            cwd=self.root,
            capture_output=True,
            check=False,
        )
        return p.stdout if p.returncode == 0 else None

    def read_head(self, path: str) -> bytes | None:
        """Content of `path` in the working tree (what `make gate` is about to commit)."""
        f = self.root / path
        return f.read_bytes() if f.is_file() else None


def build_phase_active(ctx: Ctx) -> bool:
    """True only with the explicit flag AND while origin has no tag v0.1.0 (fail closed)."""
    if not ctx.build_phase_flag:
        return False
    p = subprocess.run(
        ["git", "ls-remote", "--tags", "origin", RELEASE_TAG],
        cwd=ctx.root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return p.returncode == 0 and p.stdout.strip() == ""


@dataclass(frozen=True)
class Change:
    status: str  # A, M, D, R, T
    path: str
    old_path: str | None = None


def changes(ctx: Ctx) -> list[Change]:
    """Files changed from the merge base to the working tree, plus untracked files as A."""
    mb = ctx.merge_base()
    out: list[Change] = []
    if mb:
        raw = git(ctx.root, "diff", "--name-status", "-M", "-z", mb)
        parts = raw.split("\0")
        i = 0
        while i < len(parts) and parts[i]:
            st = parts[i][0]
            if st in "RC":
                out.append(
                    Change("R" if st == "R" else "A", parts[i + 2], parts[i + 1])
                )
                i += 3
            else:
                out.append(Change(st, parts[i + 1]))
                i += 2
    else:  # no base: everything tracked is new
        out += [
            Change("A", f) for f in git(ctx.root, "ls-files", "-z").split("\0") if f
        ]
    for f in git(ctx.root, "ls-files", "-z", "--others", "--exclude-standard").split(
        "\0"
    ):
        if f:
            out.append(Change("A", f))
    return out


def numstat(ctx: Ctx) -> list[tuple[int, int, str]]:
    """(added, deleted, path) from the merge base to the working tree; binary files count 0."""
    mb = ctx.merge_base()
    rows: list[tuple[int, int, str]] = []
    if mb:
        for line in git(ctx.root, "diff", "--numstat", "-M", mb).splitlines():
            a, d, p = line.split("\t", 2)
            if "=>" in p:
                p = re.sub(r"\{.*? => (.*?)\}", r"\1", p).replace("//", "/")
                if " => " in p:
                    p = p.split(" => ")[-1]
            rows.append((0 if a == "-" else int(a), 0 if d == "-" else int(d), p))
    for ch in changes(ctx):
        if ch.status == "A" and not any(r[2] == ch.path for r in rows):
            f = ctx.root / ch.path
            try:
                n = len(f.read_text(encoding="utf-8").splitlines())
            except (OSError, UnicodeDecodeError):
                n = 0
            rows.append((n, 0, ch.path))
    return rows


def tracked_files(ctx: Ctx) -> list[str]:
    return [f for f in git(ctx.root, "ls-files", "-z").split("\0") if f]


def under(path: str, entry: str) -> bool:
    """`entry` ending in `/` is a directory prefix; otherwise an exact path."""
    return path.startswith(entry) if entry.endswith("/") else path == entry


def make_parser(description: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument(
        "--build-phase",
        action="store_true",
        help="downgrade protected-path findings to ALLOWED lines while v0.1.0 is untagged",
    )
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--online", action="store_true")
    return ap


def ctx_from(args: argparse.Namespace) -> Ctx:
    return Ctx(
        root=args.root,
        base=args.base,
        head=args.head,
        build_phase_flag=args.build_phase,
        history=args.history,
        online=args.online,
    )


def report(name: str, problems: list[str], notes: list[str] | None = None) -> int:
    for n in notes or []:
        print(f"  [{name}] {n}")
    if problems:
        print(f"FAIL {name}")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"OK   {name}")
    return 0


def run_main(name: str, check_fn, description: str, argv=None) -> int:
    args = make_parser(description).parse_args(argv)
    ctx = ctx_from(args)
    try:
        res = check_fn(ctx)
    except GateError as e:
        return report(name, [f"gate could not run: {e}"])
    problems, notes = res if isinstance(res, tuple) else (res, [])
    return report(name, problems, notes)


if __name__ == "__main__":
    sys.exit("not a command")
