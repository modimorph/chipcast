"""Issue #11: the "Adapted from" header scan reads every tracked text file, not only source files."""

from __future__ import annotations

import acceptance
import check_sources
import pytest
from _common import Ctx
from gate_support import ROOT, GateRepo

PYPROJECT = (
    '[project]\nname = "x"\nversion = "0.1.0"\n'
    'dependencies = ["pyyaml==6.0.3"]\n[dependency-groups]\ndev = ["pytest==9.2.0"]\n'
)
UPSTREAMS = """# UPSTREAMS
| Name | Role | Pinned ref | License |
|---|---|---|---|
| geoffxy/habitat | adapted code (`predictors/wave_scaling.py`) | `5f01e523a1dc` | Apache-2.0 |
| PyYAML | dependency | uv.lock | MIT |
| pytest | dev dependency | uv.lock | MIT |
"""
NOTICE = "chipcast\nAdapted code: geoffxy/habitat\n"
HEADER = "Adapted from karpathy/autoresearch@228791fb499a\n"


def repo(**extra) -> GateRepo:
    files = {"pyproject.toml": PYPROJECT, "UPSTREAMS.md": UPSTREAMS, "NOTICE": NOTICE}
    files.update(extra)
    return GateRepo(files)


def problems(r: GateRepo) -> list[str]:
    return check_sources.check(r.ctx())[0]


@pytest.mark.parametrize(
    "path",
    [
        "docs/borrowed-note.md",
        ".claude/skills/chipcast-reinforce/SKILL.md",
        "cards/h100_sxm_notes.txt",
        "scripts/helper.py",
        ".github/workflows/x.yml",
    ],
)
def test_a_header_in_any_text_file_is_found_and_judged(path):
    r = repo()
    r.write(path, f"intro\n{HEADER}more\n")
    r.commit("adapted text")
    found = check_sources.adapted_headers(r.ctx())
    assert (path, "karpathy/autoresearch", "228791fb499a") in found
    # the name has no UPSTREAMS.md row and no NOTICE line: the gate fails the file
    text = "\n".join(problems(r))
    assert path in text and "no UPSTREAMS.md row" in text and "NOTICE" in text


@pytest.mark.parametrize(
    "line",
    [
        "# Adapted from a/b@abcdef1",
        "// Adapted from a/b@abcdef1",
        "<# Adapted from a/b@abcdef1",
        " * Adapted from a/b@abcdef1",
        '"""Adapted from a/b@abcdef1',
        "<!-- Adapted from a/b@abcdef1 -->",
        "Adapted from a/b@abcdef1",
    ],
)
def test_the_header_forms_the_scan_knows(line):
    assert [h[:2] for h in check_sources.adapted_in_bytes(line.encode() + b"\n")] == [
        ("a/b", "abcdef1")
    ]


@pytest.mark.parametrize(
    "line",
    [
        'every "Adapted from <name>@<commit>" header is checked',
        "The phrase Adapted from appears in this sentence.",
        "- `check_sources`: the Adapted from rule",
        "x = 'Adapted from a/b@abcdef1'",
        "| Adapted from | a/b |",
    ],
)
def test_the_phrase_inside_a_sentence_or_string_is_not_a_header(line):
    assert check_sources.adapted_in_bytes(line.encode() + b"\n") == []


def test_a_header_after_the_first_line_of_a_file_counts():
    assert check_sources.adapted_in_bytes(b"a\nb\n  # Adapted from x/y\nc\n") == [
        ("x/y", None)
    ]


def test_the_deny_list_binary_files_and_nul_bytes_are_not_scanned():
    r = repo()
    r.write("research/archive/old.md", HEADER)
    r.write("uv.lock", HEADER)
    r.write("docs/pic.png", HEADER)
    (r.root / "docs" / "blob.dat").write_bytes(b"\0" + HEADER.encode())
    r.commit("denied")
    assert check_sources.adapted_headers(r.ctx()) == []
    assert not check_sources.scannable("research/archive/FINAL.md")
    assert check_sources.scannable("research/runs/2026-11-20-abc.md")
    assert check_sources.scannable("README.md")


def test_the_gate_file_and_the_registry_files_are_scanned_like_any_other():
    # HEADER_SCAN_SKIP is gone: a gate file is judged by what it says, not skipped by name
    assert not hasattr(check_sources, "HEADER_SCAN_SKIP")
    r = repo()
    r.write("gates/check_sources.py", f'"""x\n{HEADER}"""\n')
    r.commit("gate header")
    assert ("gates/check_sources.py", "karpathy/autoresearch", "228791fb499a") in (
        check_sources.adapted_headers(r.ctx())
    )


def test_acceptance_fires_on_a_changed_md_file_with_a_header_only():
    r = repo()
    r.write("docs/a.md", "plain text, no header\n")
    r.write("UPSTREAMS.md", UPSTREAMS + "| other | idea-only | x | none: idea only |\n")
    r.write("docs/b.md", 'it says "Adapted from" inside a sentence\n')
    r.commit("no header")
    ctx = r.ctx()
    assert acceptance.crit_adapted(ctx, acceptance.changes(ctx)) == []
    r.write("docs/c.md", f"{HEADER}")
    r.commit("header")
    ctx = r.ctx()
    got = acceptance.crit_adapted(ctx, acceptance.changes(ctx))
    assert len(got) == 1 and got[0].status == "FAIL"
    assert "karpathy/autoresearch" in got[0].detail


def test_acceptance_ignores_a_header_in_a_denied_file():
    r = repo()
    r.write("research/archive/x.md", HEADER)
    r.commit("archive")
    ctx = r.ctx()
    assert acceptance.crit_adapted(ctx, acceptance.changes(ctx)) == []


def test_without_upstreams_md_it_fails_only_after_the_tag():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    p, notes = check_sources.check(r.ctx())
    assert p == [] and any("SKIPPED until S12" in n for n in notes)
    r.tag_release_on_origin()
    p, _ = check_sources.check(r.ctx())
    assert any("UPSTREAMS.md is absent" in x and "v0.1.0" in x for x in p)


def test_the_tag_check_fails_open_when_origin_cannot_be_reached():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.tag_release_on_origin()
    import subprocess

    subprocess.run(
        ["git", "remote", "set-url", "origin", str(r.root / "nowhere")],
        cwd=r.root,
        check=True,
    )
    p, notes = check_sources.check(r.ctx())
    assert p == [] and any("SKIPPED" in n for n in notes)


def test_the_real_tree_has_exactly_the_known_headers_and_scripts_is_in_scope():
    ctx = Ctx(root=ROOT)
    found = {h[0] for h in check_sources.adapted_headers(ctx)}
    assert found == {
        "runners/net_guard.ps1",
        "runners/pc4090.sh",
        "runners/run_wsl.ps1",
        "src/chipcast/predictors/wave_scaling.py",
    }
    assert check_sources.scannable("scripts/render_sources_view.py")
    assert check_sources.scannable(
        ".claude/skills/chipcast-reinforce/scripts/dedupe.py"
    )
    assert check_sources.check(ctx)[0] == []
