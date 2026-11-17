"""S10: acceptance.py (criteria from the diff)."""

from __future__ import annotations

import acceptance
import pytest
from gate_support import ROOT, GateRepo

PYPROJECT = '[project]\nname = "x"\nversion = "0.1.0"\ndependencies = []\n'


def crits(r, **kw):
    return {c.name: c for c in acceptance.evaluate(r.ctx(**kw))[0]}


def test_comment_starts_with_the_diff_fingerprint_and_changes_with_the_diff():
    r = GateRepo({"pyproject.toml": PYPROJECT, "README.md": "a\n"})
    r.write("README.md", "b\n")
    r.commit("docs")
    c1, classes, sha1 = acceptance.evaluate(r.ctx())
    text = acceptance.render_comment(sha1, classes, c1)
    assert text.splitlines()[0] == f"<!-- chipcast-acceptance diff_sha256={sha1} -->"
    r.write("README.md", "c\n")
    r.commit("more docs")
    _, _, sha2 = acceptance.evaluate(r.ctx())
    assert sha1 != sha2 and len(sha1) == 64
    assert "docs" in classes


def test_docs_only_diff_has_no_mechanical_failure_and_version_is_skipped_in_the_build_phase():
    r = GateRepo({"pyproject.toml": PYPROJECT, "README.md": "a\n"})
    r.write("README.md", "b\n")
    r.commit("docs")
    c = crits(r)
    assert not [x for x in c.values() if x.status == "FAIL"]
    v = next(x for n, x in c.items() if n.startswith("version bump"))
    assert (
        v.status == "skipped"
        and "tag v0.1.0 absent" in v.detail
        and "patch" in v.detail
    )


def test_after_the_release_tag_the_version_and_changelog_are_enforced():
    r = GateRepo(
        {
            "pyproject.toml": PYPROJECT,
            "README.md": "a\n",
            "CHANGELOG.md": "# Changelog\n",
        }
    )
    r.tag_release_on_origin()
    r.write("README.md", "b\n")
    r.commit("docs only, no bump")
    v = next(x for n, x in crits(r).items() if n.startswith("version bump"))
    assert v.status == "FAIL"
    r.write("pyproject.toml", PYPROJECT.replace("0.1.0", "0.1.1"))
    r.commit("bump without a changelog heading")
    v = next(x for n, x in crits(r).items() if n.startswith("version bump"))
    assert v.status == "FAIL" and "CHANGELOG.md has no heading" in v.detail
    r.write("CHANGELOG.md", "# Changelog\n\n## 0.1.1 (2026-12-01)\n")
    r.commit("changelog")
    v = next(x for n, x in crits(r).items() if n.startswith("version bump"))
    assert v.status == "pass"
    r.write("pyproject.toml", PYPROJECT.replace("0.1.0", "0.2.0"))
    r.commit("too big a bump")
    v = next(x for n, x in crits(r).items() if n.startswith("version bump"))
    assert v.status == "FAIL" and "computed bump is patch" in v.detail


def test_a_secret_in_the_diff_fails_acceptance():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.write("n.txt", "ghp" + "_" + "x7Kq9ZtR2mLw4VbN8cJf3HdY6sPa1UeG0oXi\n")
    r.commit("leak")
    c = crits(r)
    assert c["check_no_secrets is clean"].status == "FAIL"


def test_new_predictor_must_not_be_default_and_needs_a_new_test():
    files = {"pyproject.toml": PYPROJECT, "src/chipcast/predictors/base.py": "x = 1\n"}
    r = GateRepo(files)
    r.write(
        "src/chipcast/predictors/shiny.py",
        'class Shiny:\n    name = "shiny"\n    tier = "default"\n',
    )
    r.commit("shiny")
    c = crits(r)
    assert (
        c[
            "src/chipcast/predictors/shiny.py: tier is candidate or rough_prior, never default"
        ].status
        == "FAIL"
    )
    assert c["a new test file is in the diff"].status == "FAIL"
    r.write(
        "src/chipcast/predictors/shiny.py",
        'class Shiny:\n    name = "shiny"\n    tier = "candidate"\n',
    )
    r.write("tests/test_shiny.py", "def test_x():\n    pass\n")
    r.commit("fix tier, add test")
    c = crits(r)
    assert (
        c[
            "src/chipcast/predictors/shiny.py: tier is candidate or rough_prior, never default"
        ].status
        == "pass"
    )
    assert c["a new test file is in the diff"].status == "pass"


def test_value_on_page_needs_the_value_and_a_unit():
    page = "The H100 SXM provides 3.35 TB/s of memory bandwidth and 132 SMs."
    assert acceptance.value_on_page(page, "mem_bandwidth_gb_s", 3350)[0]
    assert acceptance.value_on_page(page, "sm_count", 132)[0]
    assert not acceptance.value_on_page(page, "mem_bandwidth_gb_s", 3000)[0]
    assert not acceptance.value_on_page("bandwidth 3350", "mem_bandwidth_gb_s", 3350)[
        0
    ]  # no unit
    assert acceptance.value_on_page("peak 989 TFLOPS dense", "peak_tflops.bf16", 989)[0]
    assert not acceptance.value_on_page("peak 1989 TFLOPS", "peak_tflops.bf16", 989)[
        0
    ]  # inside a longer number
    assert acceptance.value_on_page("boost clock 1.98 GHz", "boost_clock_mhz", 1980)[0]
    ok, why = acceptance.value_on_page("x", "features.fp8", True)
    assert not ok and "checked by a person" in why


def test_page_text_strips_html_and_scripts():
    t = acceptance.page_text(
        b"<html><script>var x=3350;</script><p>3.35 TB/s</p></html>",
        "text/html",
        "https://x/",
    )
    assert "3.35 TB/s" in t and "3350" not in t


@pytest.mark.parametrize("n", [0, 1])
def test_card_value_change_needs_two_sources_and_a_ledger_reference_for_measured(n):
    import yaml

    def card(bw_value, source, note, provenance="spec"):
        d = yaml.safe_load((ROOT / "cards" / "h100_sxm.yaml").read_text())
        d["mem_bandwidth_gb_s"] = {
            "value": bw_value,
            "provenance": provenance,
            "source": source,
            "date": "2026-11-17",
            "note": note,
        }
        return yaml.safe_dump(d)

    base = card(3350, "https://example.com/a", "also https://example.org/b")
    r = GateRepo({"pyproject.toml": PYPROJECT, "cards/h100_sxm.yaml": base})
    if n == 0:  # one source only
        r.write(
            "cards/h100_sxm.yaml", card(3000, "https://example.com/a", "single source")
        )
        r.commit("one source")
        c = [x for x in acceptance.evaluate(r.ctx())[0] if "two independent" in x.name]
        assert c and c[0].status == "FAIL"
    else:  # two sources, offline: manual, not a pass
        r.write(
            "cards/h100_sxm.yaml",
            card(3000, "https://example.com/a", "also https://example.org/b"),
        )
        r.commit("two sources")
        c = [
            x
            for x in acceptance.evaluate(r.ctx())[0]
            if "appear on each cited page" in x.name
        ]
        assert c and c[0].status == "manual" and "offline" in c[0].detail
        r.write(
            "cards/h100_sxm.yaml",
            card(3100, "https://example.com/a", "m", provenance="measured"),
        )
        r.commit("measured without a ledger reference")
        c = [x for x in acceptance.evaluate(r.ctx())[0] if "measured field" in x.name]
        assert c and c[0].status == "FAIL"


def test_sources_jsonl_criteria_and_manual_dedupe_key():
    from test_gate_sources import row

    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.write("scripts/render_sources_view.py", "import sys\nsys.stdout.write('V\\n')\n")
    r.write("research/SOURCES.view.md", "V\n")
    r.write("research/sources.jsonl", row(1) + "\n")
    r.commit("one row")
    c = crits(r)
    assert (
        c["sources.jsonl: appended only, canonical lines, view re-rendered"].status
        == "pass"
    )
    assert c["each new link resolves (HTTP 200 or a valid redirect)"].status == "manual"
    assert c["each new `id` equals the dedupe key of its link"].status == "manual"


def test_cli_exit_code_follows_failures(tmp_path):
    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.write("n.txt", "ghp" + "_" + "x7Kq9ZtR2mLw4VbN8cJf3HdY6sPa1UeG0oXi\n")
    r.commit("leak")
    out = tmp_path / "c.md"
    assert (
        acceptance.main(["--root", str(r.root), "--base", "base", "--out", str(out)])
        == 1
    )
    assert out.read_text().startswith("<!-- chipcast-acceptance diff_sha256=")
