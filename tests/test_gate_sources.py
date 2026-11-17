"""S10: check_sources (UPSTREAMS.md rules and the sources.jsonl rules)."""

from __future__ import annotations

import check_sources
from gate_support import GateRepo

from chipcast.schema import SourceRow

PYPROJECT = (
    '[project]\nname = "x"\nversion = "0.1.0"\n'
    'dependencies = ["pydantic==2.14.2", "pyyaml==6.0.3"]\n'
    '[dependency-groups]\ndev = ["pytest==9.2.0"]\n'
)
UPSTREAMS = """# UPSTREAMS
| Name | Role | Pinned ref | License |
|---|---|---|---|
| geoffxy/habitat | adapted code (`predictors/wave_scaling.py`) | `5f01e523a1dc` | Apache-2.0 |
| pydantic, PyYAML | dependency | uv.lock | MIT |
| pytest | dev dependency | uv.lock | MIT |
| opentimestamps-client (`ots`) | **tool** (external CLI, not imported) | 0.8.0 | LGPL-3.0-or-later |
| karpathy/autoresearch | idea-only (keep/reset loop) | `228791fb499a` | none: idea only |
"""
NOTICE = "chipcast\nAdapted code: geoffxy/habitat\n"


def row(i: int, status: str = "seed", link: str | None = None) -> str:
    return SourceRow(
        id=f"arxiv:2405.{i:05d}",
        score=90,
        summary="a | pipe, and ünïcode",
        year=2024,
        label="paper",
        language="English",
        link=link or f"https://arxiv.org/abs/2405.{i:05d}",
        status=status,
        added_date="2026-11-17",
        source_run="seed-2026-11-17",
    ).to_line()


def problems(r: GateRepo):
    return check_sources.check(r.ctx())[0]


def good_repo(**extra):
    files = {
        "pyproject.toml": PYPROJECT,
        "UPSTREAMS.md": UPSTREAMS,
        "NOTICE": NOTICE,
        "src/chipcast/predictors/wave_scaling.py": '"""x\n\nAdapted from geoffxy/habitat@5f01e523a1dc30dbfbaaa39cf4880a534c7781a2\n"""\n',
    }
    files.update(extra)
    return GateRepo(files)


def test_a_complete_upstreams_file_passes():
    assert problems(good_repo()) == []


def test_without_upstreams_md_the_rules_are_skipped_loudly():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    p, notes = check_sources.check(r.ctx())
    assert p == [] and any("SKIPPED until S12" in n for n in notes)


def test_a_dependency_without_a_row_fails():
    r = good_repo()
    r.write(
        "pyproject.toml",
        PYPROJECT.replace('"pyyaml==6.0.3"', '"pyyaml==6.0.3", "rapidfuzz==3.14.6"'),
    )
    r.commit("dep")
    assert any("rapidfuzz" in p for p in problems(r))


def test_an_adapted_header_needs_a_row_a_notice_line_and_a_commit():
    r = good_repo()
    r.write("src/chipcast/x.py", "# Adapted from someone/else@abcdef1\n")
    r.write("src/chipcast/y.py", "# Adapted from geoffxy/habitat\n")
    r.commit("adapted")
    text = "\n".join(problems(r))
    assert "someone/else" in text and "no UPSTREAMS.md row" in text
    assert "names no commit" in text


def test_license_allowlist_and_the_ots_rule():
    r = good_repo()
    bad = UPSTREAMS.replace(
        "| pytest | dev dependency | uv.lock | MIT |",
        "| pytest | dev dependency | uv.lock | GPL-3.0-only |",
    )
    r.write("UPSTREAMS.md", bad)
    r.commit("gpl")
    assert any("pytest" in p and "allowlist" in p for p in problems(r))
    r2 = good_repo()
    r2.write(
        "UPSTREAMS.md",
        UPSTREAMS.replace("**tool** (external CLI, not imported)", "dependency"),
    )
    r2.commit("ots as dependency")
    assert any("only with role 'tool'" in p for p in problems(r2))


def test_ots_may_never_be_a_pyproject_dependency():
    r = good_repo()
    r.write(
        "pyproject.toml",
        PYPROJECT.replace(
            '"pyyaml==6.0.3"', '"pyyaml==6.0.3", "opentimestamps-client==0.8.0"'
        ),
    )
    r.commit("ots dep")
    assert any("LGPL" in p for p in problems(r))


def test_idea_only_rows_need_no_license():
    assert problems(good_repo()) == []  # the autoresearch row has "none: idea only"


# ------------------------------------------------------------------ sources.jsonl


def jsonl_repo(base_lines: list[str] | None = None):
    r = GateRepo(
        {
            "pyproject.toml": PYPROJECT,
            **(
                {"research/sources.jsonl": "".join(x + "\n" for x in base_lines)}
                if base_lines
                else {}
            ),
        }
    )
    return r


def test_absent_or_empty_sources_jsonl_passes():
    assert problems(jsonl_repo()) == []
    r = jsonl_repo()
    r.write("research/sources.jsonl", "")
    r.commit("empty")
    assert problems(r) == []


def test_non_empty_file_needs_the_view_renderer_and_a_fresh_view():
    r = jsonl_repo()
    r.write("research/sources.jsonl", row(1) + "\n")
    r.commit("rows")
    assert any("render_sources_view.py is missing" in p for p in problems(r))
    r.write(
        "scripts/render_sources_view.py", "import sys\nsys.stdout.write('VIEW\\n')\n"
    )
    r.commit("renderer")
    assert any("SOURCES.view.md is missing" in p for p in problems(r))
    r.write("research/SOURCES.view.md", "STALE\n")
    r.commit("stale view")
    assert any("stale" in p for p in problems(r))
    r.write("research/SOURCES.view.md", "VIEW\n")
    r.commit("fresh view")
    assert problems(r) == []


def valid_repo(lines):
    r = jsonl_repo()
    r.write(
        "scripts/render_sources_view.py", "import sys\nsys.stdout.write('VIEW\\n')\n"
    )
    r.write("research/SOURCES.view.md", "VIEW\n")
    r.write("research/sources.jsonl", "".join(x + "\n" for x in lines))
    r.commit("sources")
    return r


def test_valid_file_with_status_events_passes_and_a_pipe_round_trips():
    r = valid_repo([row(1), row(2), row(1, "withdrawn")])
    assert problems(r) == []


def test_non_canonical_line_fails():
    r = valid_repo([row(1)])
    r.write(
        "research/sources.jsonl", row(1).replace('"score":90', '"score": 90') + "\n"
    )
    r.commit("spaces")
    assert any("canonical" in p for p in problems(r))


def test_wrong_key_order_and_crlf_fail():
    import json

    r = valid_repo([row(1)])
    d = json.loads(row(1))
    reordered = json.dumps(
        dict(reversed(list(d.items()))), separators=(",", ":"), ensure_ascii=False
    )
    r.write("research/sources.jsonl", reordered + "\n")
    r.commit("order")
    assert any("canonical" in p for p in problems(r))
    r.write("research/sources.jsonl", row(1) + "\r\n")
    r.commit("crlf")
    assert any("LF" in p or "line break" in p or "canonical" in p for p in problems(r))


def test_duplicate_id_and_status_fails():
    r = valid_repo([row(1), row(1)])
    assert any("duplicate id+status" in p for p in problems(r))


def test_old_file_must_stay_a_byte_prefix():
    r = jsonl_repo([row(1), row(2)])
    r.write(
        "scripts/render_sources_view.py", "import sys\nsys.stdout.write('VIEW\\n')\n"
    )
    r.write("research/SOURCES.view.md", "VIEW\n")
    r.write("research/sources.jsonl", row(2) + "\n" + row(1) + "\n")  # reordered
    r.commit("reorder")
    assert any("byte prefix" in p for p in problems(r))
    r.write("research/sources.jsonl", row(1) + "\n" + row(2) + "\n" + row(3) + "\n")
    r.commit("append")
    assert problems(r) == []
    r.write("research/sources.jsonl", "")
    r.commit("emptied")
    assert any("emptied or deleted" in p for p in problems(r))
