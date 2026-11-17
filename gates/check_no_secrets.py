#!/usr/bin/env python3
"""Secret gate (v3 S10). Three parts:

1. gitleaks 8.30.1 on the commits `base..HEAD` (CI: `--history` scans the whole history).
   A missing or different gitleaks fails (fail closed), as the pre-commit hook does.
2. Tracked files that match the `.gitignore` secret patterns: `.env*` (not `.env.example`),
   `*.pem` (outside `ledger/witness/tsa-chain/`), `*.key`, `*.p12`, `.modal.toml`, `credentials*`,
   and anything else `git ls-files -ci --exclude-standard` lists (a tracked file that git would ignore).
3. Tracked text files that contain a Modal token id or secret, a LiteLLM door key, a GitHub token
   (`ghp_`, `gho_`, `ghs_`, `ghu_`, `ghr_`, `github_pat_`) or a private key block.

Patterns are built so this file does not match itself.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import Ctx, run_main, tracked_files

GITLEAKS_VERSION = "8.30.1"
SECRET_NAME = re.compile(
    r"(^|/)(\.env(\..+)?|[^/]*\.(pem|key|p12)|\.modal\.toml|credentials[^/]*)$"
)
NAME_EXEMPT = (
    re.compile(r"(^|/)\.env\.example$"),
    re.compile(r"^ledger/witness/tsa-chain/[^/]+\.pem$"),
)
CONTENT = {
    "Modal token id": re.compile(r"\bak-[A-Za-z0-9]{20,}\b"),
    "Modal token secret": re.compile(r"\bas-[A-Za-z0-9]{20,}\b"),
    "LiteLLM door key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "GitHub token": re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
    ),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
MAX_SCAN_BYTES = 2_000_000


def name_problems(files: list[str]) -> list[str]:
    out = []
    for f in files:
        if SECRET_NAME.search(f) and not any(x.search(f) for x in NAME_EXEMPT):
            out.append(f"{f}: tracked file name matches a secret pattern")
    return out


def content_problems(root: Path, files: list[str]) -> list[str]:
    out = []
    for f in files:
        p = root / f
        try:
            if not p.is_file() or p.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # binary or unreadable
        for label, rx in CONTENT.items():
            m = rx.search(text)
            if m:
                line = text.count("\n", 0, m.start()) + 1
                out.append(f"{f}:{line}: looks like a {label} (value not printed)")
    return out


def ignored_but_tracked(root: Path) -> list[str]:
    p = subprocess.run(
        ["git", "ls-files", "-z", "-ci", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return [
        f"{f}: tracked, but .gitignore says it must never be"
        for f in p.stdout.split("\0")
        if f
    ]


def gitleaks_problems(ctx: Ctx) -> list[str]:
    exe = shutil.which("gitleaks")
    if exe is None:
        return [f"gitleaks {GITLEAKS_VERSION} is not on PATH (fail closed)"]
    v = subprocess.run([exe, "version"], capture_output=True, text=True, check=False)
    if v.stdout.strip() != GITLEAKS_VERSION:
        return [f"gitleaks is {v.stdout.strip()!r}, need {GITLEAKS_VERSION}"]
    cmd = [exe, "git", "--redact", "--no-banner", "--exit-code", "1", "--verbose"]
    if not ctx.history:
        mb = ctx.merge_base()
        if not mb:  # no base: scan everything
            pass
        else:
            cmd += ["--log-opts", f"{mb}..{ctx.head}"]
    cmd.append(str(ctx.root))
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode == 0:
        return []
    lines = [x for x in (p.stdout + p.stderr).splitlines() if x.strip()]
    keep = [x for x in lines if re.search(r"RuleID|File|Commit|Line|leaks found", x)]
    return ["gitleaks reported leaks: " + " | ".join(keep[:12])]


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    files = tracked_files(ctx)
    problems = name_problems(files)
    problems += ignored_but_tracked(ctx.root)
    problems += content_problems(ctx.root, files)
    problems += gitleaks_problems(ctx)
    scope = "full history" if ctx.history else f"{ctx.base}..{ctx.head}"
    return problems, [f"gitleaks scope: {scope}; scanned {len(files)} tracked files"]


def main(argv=None) -> int:
    return run_main("check_no_secrets", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
