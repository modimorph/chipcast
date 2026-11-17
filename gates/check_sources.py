#!/usr/bin/env python3
"""Source and license gate (v3 S10, as v2 with the v3 changes).

UPSTREAMS.md (enforced since S12 created the file; the skip branch below only covers a tree that
has no UPSTREAMS.md at all, and `UPSTREAMS.md` is append-only, so it cannot be deleted later):
- every dependency in `pyproject.toml` (runtime and dev groups) has a row;
- every "Adapted from <name>[@<commit>]" header in a tracked source file has a row, and NOTICE
  names it;
- every row's license is in the allowlist (MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause). Rows with
  role `idea-only` need none. LGPL `ots` (opentimestamps-client) may appear only with role `tool`;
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
from _common import Ctx, run_main, tracked_files

from chipcast.schema import parse_sources_text

ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"}
ADAPTED = re.compile(r"Adapted from\s+([^\s@]+)(?:@([0-9a-f]{7,40}))?")
SOURCE_SUFFIXES = (".py", ".sh", ".ps1", ".yaml", ".yml", ".toml")
SOURCE_DIRS = ("src/", "runners/", "bench/", "scripts/", "gates/")
# This file quotes the phrase "Adapted from" in its docstring, regex and messages. It adapts nothing.
HEADER_SCAN_SKIP = frozenset({"gates/check_sources.py"})


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def dist_name(s: str) -> str:
    return s.lower().replace("_", "-")


def parse_table(text: str) -> list[dict[str, str]]:
    """Rows of every markdown table whose header starts with `Name` and has `Role`, `License`."""
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    for line in text.splitlines():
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
            continue
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
            continue
        if len(cells) == len(header):
            rows.append(dict(zip(header, cells, strict=True)))
    return rows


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


def upstream_problems(
    upstreams: str,
    notice: str,
    pyproject_text: str,
    headers: list[tuple[str, str, str | None]],
) -> list[str]:
    out: list[str] = []
    rows = parse_table(upstreams)
    if not rows:
        return [
            "UPSTREAMS.md: no table with the columns Name | Role | ... | License found"
        ]
    name_tokens = [
        {dist_name(t) for t in re.findall(r"[A-Za-z0-9_.\-]+", col(r, "name"))}
        for r in rows
    ]
    for dep in sorted(dependencies(pyproject_text)):
        if not any(dep in toks for toks in name_tokens):
            out.append(f"UPSTREAMS.md has no row for dependency {dep!r}")
    notice_n = norm_name(notice)
    for path, name, commit in headers:
        if not commit:
            out.append(f"{path}: 'Adapted from {name}' names no commit")
        n = norm_name(name)
        if not any(
            n in norm_name(col(r, "name")) or norm_name(col(r, "name")) in n
            for r in rows
        ):
            out.append(f"{path}: 'Adapted from {name}' has no UPSTREAMS.md row")
        if n not in notice_n:
            out.append(f"{path}: 'Adapted from {name}' is not named in NOTICE")
    for r in rows:
        name, role, lic = col(r, "name"), col(r, "role").lower(), col(r, "license")
        if "idea-only" in role or "idea only" in role:
            continue
        is_ots = "opentimestamps" in name.lower() or re.search(r"\bots\b", name.lower())
        if is_ots:
            if not re.match(r"\W*tool\b", role):
                out.append(
                    f"{name}: LGPL ots may appear only with role 'tool', not {role!r}"
                )
            continue
        tokens = [t.strip() for t in re.split(r"[/,;]| OR | AND ", lic) if t.strip()]
        bad = [t for t in tokens if t not in ALLOWED_LICENSES]
        if not tokens or bad:
            out.append(
                f"{name}: license {lic!r} is not in the allowlist {sorted(ALLOWED_LICENSES)}"
            )
    return out


def adapted_headers(ctx: Ctx) -> list[tuple[str, str, str | None]]:
    found = []
    for f in tracked_files(ctx):
        if f in HEADER_SCAN_SKIP:
            continue
        if f.startswith(SOURCE_DIRS) and f.endswith(SOURCE_SUFFIXES):
            p = ctx.root / f
            if not p.is_file():
                continue
            for m in ADAPTED.finditer(p.read_text(encoding="utf-8", errors="replace")):
                found.append((f, m.group(1), m.group(2)))
    return found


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
    up = ctx.read_head("UPSTREAMS.md")
    if up is None:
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
