"""S14: dedupe key function, the one-time converter, the view renderer, and the real sources tree."""

from __future__ import annotations

import hashlib
import importlib.util
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from chipcast.schema import SourceRow, parse_sources_text

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "research/archive/FINAL-SOURCES-2026-11-17.md"
SOURCES = ROOT / "research/sources.jsonl"
VIEW = ROOT / "research/SOURCES.view.md"
# sha256 of chip-sim-research/FINAL-SOURCES.md before the "Superseded" line was added (S14 step 1)
ARCHIVE_SHA256 = "7322dc17e0804554c3d69743a5c674fe37bb407433a0751291c96365db06aa67"


def load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


dedupe = load("s14_dedupe", ".claude/skills/chipcast-reinforce/scripts/dedupe.py")
convert = load("s14_convert", "scripts/convert_sources.py")
render = load("s14_render", "scripts/render_sources_view.py")


def archive_links() -> list[str]:
    rows = [
        x for x in ARCHIVE.read_text(encoding="utf-8").split("\n") if x.startswith("| ")
    ]
    return [re.search(r"\| (\S+) \|$", x).group(1) for x in rows[1:]]


def test_golden_key_vectors():
    assert dedupe._self_test_vectors() == []


def test_key_is_a_valid_source_id_and_stable():
    for link in archive_links():
        k = dedupe.key(link)
        assert k == dedupe.key(link)
        SourceRow(
            id=k,
            score=1,
            summary="s",
            year=2024,
            label="l",
            language="English",
            link=link,
            status="seed",
            added_date="2026-11-17",
            source_run="r",
        )


def test_wayback_wrapper_unwraps_to_the_same_key():
    u = "https://www.rightnowai.co/blog/cuda-kernel-emulation-architecture"
    assert dedupe.key("https://web.archive.org/web/20251111110328/" + u) == dedupe.key(
        u
    )
    assert dedupe.key(
        "https://web.archive.org/web/20251111110328if_/" + u
    ) == dedupe.key(u)


def test_pipe_in_a_summary_round_trips_through_convert_and_view():
    table = (
        "| Score | Summary | Year | Label | Language | Link |\n|---|---|---|---|---|---|\n"
        "| 90 | a \\| b and c | 2024 | paper | English | https://arxiv.org/abs/2405.05465 |\n"
    )
    [row] = convert.convert(table)
    assert row.summary == "a | b and c"
    assert parse_sources_text(row.to_line() + "\n")[0].summary == "a | b and c"
    assert "a \\| b and c" in render.render(row.to_line() + "\n")


def test_exact_duplicates_are_found():
    r = {
        "id": "arxiv:2405.05465",
        "link": "https://arxiv.org/abs/2405.05465v2",
        "status": "seed",
    }
    assert dedupe.exact_duplicates([r]) == []
    assert dedupe.exact_duplicates([r, r]) != []
    assert dedupe.exact_duplicates([r, {**r, "status": "adopted"}]) == []
    assert dedupe.exact_duplicates([{**r, "id": "arxiv:1111.11111"}]) != []


def test_converter_refuses_to_overwrite(tmp_path):
    out = tmp_path / "s.jsonl"
    out.write_text("x")
    assert convert.main([str(ARCHIVE), str(out)]) == 1
    assert out.read_text() == "x"


# ---- the real tree


def test_archive_is_the_original_file():
    assert hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() == ARCHIVE_SHA256


def test_sources_file_matches_the_archive():
    text = SOURCES.read_text(encoding="utf-8")
    rows = parse_sources_text(text)  # canonical form, LF, final newline
    assert len(rows) == 150
    assert text.count("\n") == 150
    assert [r.link for r in rows] == archive_links()
    assert all(c == 1 for c in Counter(r.link for r in rows).values())
    assert {(r.status, r.added_date, r.source_run) for r in rows} == {
        ("seed", "2026-11-17", "seed-2026-11-17")
    }
    assert all(r.id == dedupe.key(r.link) for r in rows)
    assert dedupe.exact_duplicates([r.model_dump() for r in rows]) == []
    # the converter reproduces the committed bytes
    assert (
        "".join(r.to_line() + "\n" for r in convert.convert(ARCHIVE.read_text("utf-8")))
        == text
    )


def test_view_is_fresh_and_records_the_line_5_fix():
    p = subprocess.run(
        [sys.executable, str(ROOT / "scripts/render_sources_view.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert p.stdout == VIEW.read_text(encoding="utf-8")
    assert "Fix of the old line 5" in p.stdout


def test_self_test_cli_passes():
    p = subprocess.run(
        [
            sys.executable,
            str(ROOT / ".claude/skills/chipcast-reinforce/scripts/dedupe.py"),
            "--self-test",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, p.stdout
    assert "exact-key duplicates: 0" in p.stdout


@pytest.mark.parametrize("bad", ["", "ftp://x"])
def test_key_never_raises_on_odd_input(bad):
    assert dedupe.key(bad).startswith("url:")
