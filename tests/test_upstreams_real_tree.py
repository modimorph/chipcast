"""S12: UPSTREAMS.md and NOTICE of the real tree agree with what is really pinned."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import check_sources

ROOT = Path(__file__).resolve().parents[1]


def rows() -> list[dict[str, str]]:
    return check_sources.parse_table(
        (ROOT / "UPSTREAMS.md").read_text(encoding="utf-8")
    )


def row_for(name: str) -> dict[str, str]:
    # UPSTREAMS.md is event-style (18 Nov 2026): the LAST row per name is the current one.
    hits = [
        r
        for r in rows()
        if check_sources.norm_name(check_sources.col(r, "name"))
        == check_sources.norm_name(name)
    ]
    assert hits, f"no UPSTREAMS.md row for {name}"
    return hits[-1]


def test_upstreams_and_notice_exist_in_the_tree():
    assert (ROOT / "UPSTREAMS.md").is_file()
    assert (ROOT / "NOTICE").is_file()
    assert len(rows()) >= 25


def test_every_row_has_all_columns_filled():
    for r in rows():
        for key in (
            "name",
            "role",
            "upstream",
            "pinned",
            "license",
            "where",
            "accuracy",
            "added",
        ):
            assert check_sources.col(r, key), (
                f"{check_sources.col(r, 'name')}: empty {key}"
            )


def test_dependency_versions_equal_uv_lock():
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {p["name"]: p["version"] for p in lock["package"]}
    deps = check_sources.dependencies(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert deps
    for dep in sorted(deps):
        pinned = check_sources.col(row_for(dep), "pinned")
        assert pinned.split()[0] == locked[dep], (
            f"{dep}: row says {pinned}, uv.lock says {locked[dep]}"
        )


def test_pyproject_pins_equal_the_lock_and_the_runner_pins():
    # the Modal image and the torch row repeat pins that live in code
    from chipcast import runner_gate

    assert runner_gate.TORCH_PIN in check_sources.col(row_for("torch"), "pinned")
    assert check_sources.col(row_for("PyYAML"), "pinned") == runner_gate.PYYAML_PIN
    assert check_sources.col(row_for("rfc3161-client"), "pinned").startswith(
        runner_gate.RFC3161_PIN
    )


def test_workflow_pins_equal_the_rows():
    action = (ROOT / ".github/actions/setup-chipcast/action.yml").read_text(
        encoding="utf-8"
    )
    checkout = (ROOT / ".github/workflows/gate.yml").read_text(encoding="utf-8")
    assert re.search(r"astral-sh/setup-uv@([0-9a-f]{40})", action).group(
        1
    ) in check_sources.col(row_for("astral-sh/setup-uv"), "pinned")
    assert re.search(r"actions/checkout@([0-9a-f]{40})", checkout).group(
        1
    ) in check_sources.col(row_for("actions/checkout"), "pinned")
    gitleaks_version = re.search(r"v=([0-9.]+)", action).group(1)
    assert check_sources.col(row_for("gitleaks"), "pinned").startswith(
        f"v{gitleaks_version}"
    )


def test_every_adapted_header_names_a_commit_that_equals_its_row():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    class_ctx = _ctx()
    headers = check_sources.adapted_headers(class_ctx)
    assert len(headers) >= 4
    for path, name, commit in headers:
        assert commit, f"{path}: no commit"
        assert commit in check_sources.col(row_for(name), "pinned"), (
            f"{path}: {name}@{commit} differs from its row"
        )
        assert name in notice


def test_ots_is_a_tool_row_and_not_a_dependency():
    assert check_sources.col(
        row_for("opentimestamps-client (`ots`)"), "role"
    ).startswith("tool")
    deps = check_sources.dependencies(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert not [d for d in deps if d.startswith("opentimestamps")]


def test_habitat_notice_carries_the_upstream_copyright_lines():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    for who in ("Geoffrey Yu", "Yubo Gao", "Pavel Golikov", "Gennady Pekhimenko"):
        assert f"Copyright 2021 {who}" in notice


def test_the_gate_does_not_flag_its_own_adapted_from_text():
    assert "gates/check_sources.py" not in {
        h[0] for h in check_sources.adapted_headers(_ctx())
    }


def _ctx():
    from gate_support import GateRepo

    files = {
        str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
        for d in ("src", "runners", "bench", "gates")
        for p in (ROOT / d).rglob("*")
        if p.is_file() and p.suffix in check_sources.SOURCE_SUFFIXES
    }
    return GateRepo(files).ctx()
