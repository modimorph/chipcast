#!/usr/bin/env python3
"""Decision for `release.yml` (v3 S11): create the tag `v<version>` or not.

    python3 gates/release_check.py --before <sha of main before the push>

Prints `create v<version>` or `noop <reason>` and exits 0, or prints the reason and exits 1.
Version = `[project].version` in `pyproject.toml` at HEAD. Rules:
- tag `v<version>` exists on origin, version unchanged in this push: noop (already released);
- tag exists and the version CHANGED in this push: fail (a bump must not reuse a released version);
- tag absent and `CHANGELOG.md` has the heading `## <version>`: create;
- tag absent, no heading, version CHANGED in this push: fail (v3: the heading must exist);
- tag absent, no heading, version unchanged: noop. This is the build phase: pushes go straight to
  main with version 0.1.0 and no CHANGELOG yet, so no push may fail or tag by accident. S17 adds
  the `## 0.1.0` heading, and that push creates `v0.1.0`.
The tag itself is created by the workflow with the default `GITHUB_TOKEN`, never by an agent.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ZERO = "0" * 40


def version_at(root: Path, ref: str | None) -> str | None:
    if ref is None or ref == ZERO:
        return None
    p = subprocess.run(
        ["git", "show", f"{ref}:pyproject.toml"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        return None
    return tomllib.loads(p.stdout).get("project", {}).get("version")


def tag_on_origin(root: Path, tag: str) -> bool | None:
    p = subprocess.run(
        ["git", "ls-remote", "--tags", "origin", tag],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return None if p.returncode != 0 else p.stdout.strip() != ""


def decide(root: Path, before: str | None) -> tuple[bool, str]:
    """(ok, message). ok=True with a message starting `create` or `noop`; ok=False is a failure."""
    now = version_at(root, "HEAD")
    if not now or not re.fullmatch(r"\d+\.\d+\.\d+", now):
        return False, f"pyproject.toml version {now!r} is not MAJOR.MINOR.PATCH"
    changed = version_at(root, before) != now
    tag = f"v{now}"
    exists = tag_on_origin(root, tag)
    if exists is None:
        return False, "origin unreachable: cannot tell whether the tag exists"
    log = (
        (root / "CHANGELOG.md").read_text(encoding="utf-8")
        if (root / "CHANGELOG.md").is_file()
        else ""
    )
    heading = re.search(rf"^## {re.escape(now)}\b", log, re.MULTILINE) is not None
    if exists:
        if changed:
            return (
                False,
                f"tag {tag} already exists and the version changed to it in this push",
            )
        return True, f"noop: {tag} is already released and the version did not change"
    if heading:
        return True, f"create {tag}"
    if changed:
        return (
            False,
            f"version changed to {now} but CHANGELOG.md has no heading '## {now}'",
        )
    return (
        True,
        f"noop: version {now} is not released and has no CHANGELOG heading yet (build phase)",
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--before", default=None)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    a = ap.parse_args(argv)
    ok, msg = decide(a.root, a.before)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
