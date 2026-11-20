#!/usr/bin/env python3
"""Source and license gate (v3 S10, as v2 with the v3 changes).

UPSTREAMS.md (enforced since S12 created the file; the skip branch below only covers a tree that
has no UPSTREAMS.md at all, and `UPSTREAMS.md` is append-only, so it cannot be deleted later):
- every dependency in `pyproject.toml` (runtime and dev groups) has a row;
- UPSTREAMS.md is event-style like sources.jsonl: a later row with the same Name replaces the
  earlier one. Every rule below reads the last row per name (18 Nov 2026, S12 review P1-2);
- a table row with the wrong cell count, an empty Name/Role/Pinned/License cell, or a table line
  outside a recognized table is an error (P2-2);
- every "Adapted from <name>@<commit>" header in ANY tracked text file (issue #11: source, skill,
  note, card, doc; only `research/archive/`, `uv.lock` and binary files are skipped) matches
  exactly one row by
  exact name; that row has role `adapted code`, an allowlisted license, and a pinned cell that
  holds the header's commit (one is a prefix of the other, at least 7 hex chars); NOTICE names it (P1-1);
- every row's license is in the allowlist (MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause). Only rows
  whose role STARTS with `idea-only` need none. The LGPL `opentimestamps-client` row (exact name,
  license LGPL-3.0-or-later) may appear only with role `tool`; no other row is exempt (P2-1);
- `opentimestamps*` is never a dependency in `pyproject.toml`.

research/sources.jsonl (passes while the file is absent or empty; S14 fills it):
- parse_sources_text: LF, final newline, every line canonical with the section 4.3 keys in order;
- the old file (at the merge base) is a byte prefix of the new file;
- no two lines share the same `id` and `status`;
- non-empty file: `scripts/render_sources_view.py` must exist, print the view to stdout, and its
  output must equal `research/SOURCES.view.md`.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from _common import RELEASE_TAG, Ctx, run_main, tracked_files

from chipcast.schema import parse_sources_text

ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"}
# A header starts a line, after an optional comment or docstring opener. A phrase in the middle of
# a sentence (a doc, a message, this file's own text) is not a header (issue #11).
ADAPTED = re.compile(
    r"^[ \t]*(?:#|//|<#|/\*|\*|\"\"\"|'''|<!--|;|%|--)?[ \t]*Adapted from\s+([^\s@]+)(?:@([0-9a-f]{7,64}))?",
    re.MULTILINE,
)
# SOURCE_SUFFIXES and SOURCE_DIRS no longer limit the scan; older tests still import them.
SOURCE_SUFFIXES = (".py", ".sh", ".ps1", ".yaml", ".yml", ".toml")
SOURCE_DIRS = ("src/", "runners/", "bench/", "scripts/", "gates/")
# Deny list of the header scan: everything else that git tracks and that is text is scanned.
SCAN_DENY_PREFIXES = ("research/archive/",)
SCAN_DENY_FILES = frozenset({"uv.lock"})
BINARY_SUFFIXES = frozenset(
    [
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tif",
        ".tiff",
        ".pdf",
        ".zip",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".tar",
        ".whl",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".pyc",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".mp3",
        ".mp4",
        ".mov",
        ".wav",
        ".parquet",
        ".safetensors",
        ".pt",
        ".bin",
        ".npy",
        ".npz",
        ".sqlite",
        ".db",
    ]
)


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def dist_name(s: str) -> str:
    return s.lower().replace("_", "-")


def parse_table_checked(text: str) -> tuple[list[dict[str, str]], list[str]]:
    """Rows of every markdown table whose header starts with `Name` and has `License`, plus errors.

    Errors: a row whose cell count differs from the header, and a `|` line outside a recognized
    table (a blank line ends a table, so rows appended after one would otherwise be ignored).
    """
    rows: list[dict[str, str]] = []
    errors: list[str] = []
    header: list[str] | None = None
    for no, line in enumerate(text.splitlines(), start=1):
        if not line.startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            if (
                cells
                and cells[0].lower() == "name"
                and any(c.lower().startswith("license") for c in cells)
            ):
                header = [c.lower() for c in cells]
            else:
                errors.append(
                    f"UPSTREAMS.md line {no}: a table row outside a recognized table"
                )
            continue
        if any(cells) and all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
            continue
        if len(cells) != len(header):
            errors.append(
                f"UPSTREAMS.md line {no}: {len(cells)} cells, the header has {len(header)}"
            )
            continue
        rows.append(dict(zip(header, cells, strict=True)))
    return rows, errors


def parse_table(text: str) -> list[dict[str, str]]:
    return parse_table_checked(text)[0]


def effective_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Event-style: the last row per normalized name wins; order of first appearance is kept."""
    last: dict[str, dict[str, str]] = {}
    for r in rows:
        last[norm_name(col(r, "name"))] = r
    return list(last.values())


def col(row: dict[str, str], prefix: str) -> str:
    for k, v in row.items():
        if k.startswith(prefix):
            return v
    return ""


def dependencies(pyproject_text: str) -> set[str]:
    data = tomllib.loads(pyproject_text)
    deps = list(data.get("project", {}).get("dependencies", []))
    for group in data.get("dependency-groups", {}).values():
        deps += [d for d in group if isinstance(d, str)]
    return {dist_name(re.split(r"[<>=!~;\[ ]", d, maxsplit=1)[0]) for d in deps}


def runtime_dependencies(pyproject_text: str) -> set[str]:
    data = tomllib.loads(pyproject_text)
    return {
        dist_name(re.split(r"[<>=!~;\[ ]", d, maxsplit=1)[0])
        for d in data.get("project", {}).get("dependencies", [])
    }


def locked_packages(lock_text: str) -> set[str]:
    """Names of every package in a `uv.lock` (direct and transitive); empty for no lock."""
    if not lock_text.strip():
        return set()
    return {
        dist_name(str(p["name"]))
        for p in tomllib.loads(lock_text).get("package", [])
        if isinstance(p, dict) and "name" in p
    }


OTS_NAME = "opentimestamps-client"
OTS_LICENSE = "LGPL-3.0-or-later"
REQUIRED_CELLS = ("name", "role", "pinned", "license")


def license_tokens(lic: str) -> list[str]:
    return [t.strip() for t in re.split(r"[/,;]| OR | AND ", lic) if t.strip()]


def license_ok(lic: str) -> bool:
    tokens = license_tokens(lic)
    return bool(tokens) and all(t in ALLOWED_LICENSES for t in tokens)


def is_idea_only(role: str) -> bool:
    return re.match(r"\W*idea[- ]only\b", role.lower()) is not None


def is_ots(name: str) -> bool:
    return re.sub(r"\s*\(.*\)\s*$", "", name).strip().lower() == OTS_NAME


def upstream_problems(
    upstreams: str,
    notice: str,
    pyproject_text: str,
    headers: list[tuple[str, str, str | None]],
) -> list[str]:
    all_rows, out = parse_table_checked(upstreams)
    if not all_rows:
        return out + [
            "UPSTREAMS.md: no table with the columns Name | Role | ... | License found"
        ]
    rows = effective_rows(all_rows)
    for r in rows:
        for key in REQUIRED_CELLS:
            if not col(r, key):
                out.append(f"{col(r, 'name') or '(no name)'}: empty {key} cell")
    name_tokens = [
        {dist_name(t) for t in re.findall(r"[A-Za-z0-9_.\-]+", col(r, "name"))}
        for r in rows
    ]
    for dep in sorted(dependencies(pyproject_text)):
        if not any(dep in toks for toks in name_tokens):
            out.append(f"UPSTREAMS.md has no row for dependency {dep!r}")
    notice_n = norm_name(notice)
    for path, name, commit in headers:
        n = norm_name(name)
        if not commit:
            out.append(f"{path}: 'Adapted from {name}' names no commit")
        if n not in notice_n:
            out.append(f"{path}: 'Adapted from {name}' is not named in NOTICE")
        hits = [r for r in rows if norm_name(col(r, "name")) == n]
        if len(hits) != 1:
            why = "has no UPSTREAMS.md row" if not hits else f"matches {len(hits)} rows"
            out.append(
                f"{path}: 'Adapted from {name}' {why} (needs exactly one row with that name)"
            )
            continue
        row = hits[0]
        if not re.match(r"\W*adapted code\b", col(row, "role").lower()):
            out.append(
                f"{path}: 'Adapted from {name}' needs role 'adapted code', the row says "
                f"{col(row, 'role')!r}"
            )
        if not license_ok(col(row, "license")):
            out.append(
                f"{path}: 'Adapted from {name}': license {col(row, 'license')!r} is not in "
                f"the allowlist {sorted(ALLOWED_LICENSES)}"
            )
        if commit:
            pins = re.findall(r"\b[0-9a-f]{7,64}\b", col(row, "pinned"))
            # same commit: one hex string is a prefix of the other (both at least 7 chars)
            if not any(p.startswith(commit) or commit.startswith(p) for p in pins):
                out.append(
                    f"{path}: 'Adapted from {name}@{commit}' differs from the pinned ref "
                    f"{col(row, 'pinned')!r}"
                )
    for r in rows:
        name, role, lic = col(r, "name"), col(r, "role"), col(r, "license")
        if is_ots(name):
            if not re.match(r"\W*tool\b", role.lower()):
                out.append(
                    f"{name}: LGPL ots may appear only with role 'tool', not {role!r}"
                )
            if lic != OTS_LICENSE:
                out.append(f"{name}: license must be {OTS_LICENSE!r}, not {lic!r}")
            continue
        if is_idea_only(role):
            continue
        if not license_ok(lic):
            out.append(
                f"{name}: license {lic!r} is not in the allowlist {sorted(ALLOWED_LICENSES)}"
            )
    return out


def scannable(path: str) -> bool:
    """True when the header scan reads this tracked path (issue #11: every text file but a deny list)."""
    if path in SCAN_DENY_FILES or path.startswith(SCAN_DENY_PREFIXES):
        return False
    return Path(path).suffix.lower() not in BINARY_SUFFIXES


def adapted_in_bytes(data: bytes) -> list[tuple[str, str | None]]:
    """(name, commit) of every header in a file's bytes; a file with a NUL byte is binary, no headers."""
    if b"\0" in data:
        return []
    text = data.decode("utf-8", errors="replace")
    return [(m.group(1), m.group(2)) for m in ADAPTED.finditer(text)]


def adapted_headers(ctx: Ctx) -> list[tuple[str, str, str | None]]:
    found = []
    for f in tracked_files(ctx):
        if not scannable(f):
            continue
        p = ctx.root / f
        if not p.is_file():
            continue
        for name, commit in adapted_in_bytes(p.read_bytes()):
            found.append((f, name, commit))
    return found


def release_tag_on_origin(ctx: Ctx) -> bool:
    """True only when `git ls-remote` reaches origin and lists the tag v0.1.0 (fails open: no origin, no tag)."""
    try:
        p = subprocess.run(
            ["git", "ls-remote", "--tags", "origin", RELEASE_TAG],
            cwd=ctx.root,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0 and p.stdout.strip() != ""


def sources_problems(ctx: Ctx) -> tuple[list[str], list[str]]:
    notes: list[str] = []
    new = ctx.read_head("research/sources.jsonl")
    old = ctx.show_base("research/sources.jsonl")
    if not new:
        notes.append(
            "research/sources.jsonl is absent or empty: jsonl rules pass until S14"
        )
        if old:
            return [
                "research/sources.jsonl was emptied or deleted (append-only)"
            ], notes
        return [], notes
    out: list[str] = []
    text = new.decode("utf-8")
    try:
        rows = parse_sources_text(text)
    except ValueError as e:
        return [f"research/sources.jsonl: {e}"], notes
    if old is not None and not new.startswith(old):
        out.append(
            "research/sources.jsonl: the old file is not a byte prefix of the new file"
        )
    seen: set[tuple[str, str]] = set()
    for i, r in enumerate(rows, start=1):
        k = (r.id, r.status)
        if k in seen:
            out.append(f"research/sources.jsonl line {i}: duplicate id+status {k}")
        seen.add(k)
    renderer = ctx.root / "scripts" / "render_sources_view.py"
    view = ctx.root / "research" / "SOURCES.view.md"
    if not renderer.is_file():
        out.append(
            "scripts/render_sources_view.py is missing (needed to check SOURCES.view.md)"
        )
    elif not view.is_file():
        out.append("research/SOURCES.view.md is missing")
    else:
        p = subprocess.run(
            [sys.executable, str(renderer)],
            cwd=ctx.root,
            capture_output=True,
            text=True,
            check=False,
        )
        if p.returncode != 0:
            out.append(
                f"scripts/render_sources_view.py failed: {p.stderr.strip()[:200]}"
            )
        elif p.stdout != view.read_text(encoding="utf-8"):
            out.append(
                "research/SOURCES.view.md is stale: it differs from a fresh render"
            )
    notes.append(f"research/sources.jsonl: {len(rows)} lines")
    return out, notes


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    notes: list[str] = []
    pyproject = (ctx.read_head("pyproject.toml") or b"").decode("utf-8")
    ots = [
        d
        for d in runtime_dependencies(pyproject) | dependencies(pyproject)
        if d.startswith("opentimestamps")
    ]
    if ots:
        problems.append(
            f"LGPL package {ots} is a pyproject dependency; ots is a tool, never a dependency"
        )
    # a transitive package never appears in pyproject.toml: read the lock too (issue #33)
    locked = sorted(
        n
        for n in locked_packages((ctx.read_head("uv.lock") or b"").decode("utf-8"))
        if n.startswith("opentimestamps")
    )
    if locked:
        problems.append(
            f"LGPL package {locked} is in uv.lock (a transitive dependency); ots is a tool, "
            "never a dependency"
        )
    up = ctx.read_head("UPSTREAMS.md")
    if up is None and release_tag_on_origin(ctx):
        problems.append(
            f"UPSTREAMS.md is absent but the tag {RELEASE_TAG} exists on origin: after the tag the "
            "dependency, adapted-header and license rules cannot be skipped"
        )
    elif up is None:
        notes.append(
            "UPSTREAMS.md absent: dependency, adapted-header and license rules SKIPPED until S12"
        )
    else:
        notice = (ctx.read_head("NOTICE") or b"").decode("utf-8")
        problems += upstream_problems(
            up.decode("utf-8"), notice, pyproject, adapted_headers(ctx)
        )
    p, n = sources_problems(ctx)
    return problems + p, notes + n


def main(argv=None) -> int:
    return run_main("check_sources", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
