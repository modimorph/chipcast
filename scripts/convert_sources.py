#!/usr/bin/env python3
"""One-time converter (v3 S14): the archived FINAL-SOURCES markdown table -> research/sources.jsonl.

Every row becomes a `status: seed` line with the id from `dedupe.key`. The summary keeps its text
exactly; a markdown-escaped pipe (`\\|`) is unescaped, a bare pipe cannot occur inside a cell
because the four cells after the summary are split from the right. Refuses to overwrite an
existing output (the file is append-only).

Usage: convert_sources.py [ARCHIVE_MD] [OUT_JSONL]
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from chipcast.schema import SourceRow, render_sources

ADDED_DATE = "2026-11-17"
SOURCE_RUN = "seed-2026-11-17"


def load_dedupe():
    p = ROOT / ".claude/skills/chipcast-reinforce/scripts/dedupe.py"
    spec = importlib.util.spec_from_file_location("chipcast_dedupe", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def parse_table(text: str) -> list[dict]:
    lines = [ln for ln in text.split("\n") if ln.startswith("| ")]
    rows = []
    for ln in lines[
        1:
    ]:  # lines[0] is the header; the |---| rule does not start with "| "
        if not ln.endswith(" |"):
            raise ValueError(f"table row does not end with ' |': {ln[:80]!r}")
        score, rest = ln[2:-2].split(" | ", 1)
        summary, year, label, language, link = rest.rsplit(" | ", 4)
        rows.append(
            {
                "score": int(score),
                "summary": summary.replace("\\|", "|"),
                "year": int(year),
                "label": label,
                "language": language,
                "link": link,
            }
        )
    return rows


def convert(text: str) -> list[SourceRow]:
    key = load_dedupe().key
    return [
        SourceRow(
            id=key(r["link"]),
            status="seed",
            added_date=ADDED_DATE,
            source_run=SOURCE_RUN,
            **r,
        )
        for r in parse_table(text)
    ]


def main(argv: list[str] | None = None) -> int:
    a = sys.argv[1:] if argv is None else argv
    src = Path(a[0]) if a else ROOT / "research/archive/FINAL-SOURCES-2026-11-17.md"
    out = Path(a[1]) if len(a) > 1 else ROOT / "research/sources.jsonl"
    if out.exists():
        print(f"refusing to overwrite {out} (append-only)", file=sys.stderr)
        return 1
    rows = convert(src.read_text(encoding="utf-8"))
    out.write_text(render_sources(rows), encoding="utf-8", newline="\n")
    print(f"wrote {len(rows)} lines to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
