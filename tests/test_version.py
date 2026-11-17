"""S10: version.py, the semver bump computed from the diff (v3 section 6.5)."""

from __future__ import annotations

import datetime as dt

import pytest

from chipcast.version import (
    Changed,
    actual_level,
    changelog_entry,
    compute_bump,
    next_version,
    parse_version,
)


def bump(*chs, **kw):
    return compute_bump(list(chs), **kw).level


def test_patch_classes():
    assert bump(Changed("M", "cards/h100_sxm.yaml")) == "patch"
    assert bump(Changed("A", "research/sources.jsonl")) == "patch"
    assert bump(Changed("M", "README.md"), Changed("A", "docs/x.md")) == "patch"
    assert bump(Changed("M", "tests/test_x.py"), Changed("M", "Makefile")) == "patch"


def test_minor_classes():
    assert bump(Changed("A", "cards/b300.yaml")) == "minor"  # a new card
    assert bump(Changed("A", "src/chipcast/predictors/new_one.py")) == "minor"
    assert bump(Changed("M", "suites/v0.yaml")) == "minor"
    assert bump(Changed("M", "src/chipcast/score.py")) == "minor"
    assert bump(Changed("M", "runners/modal_app.py")) == "minor"
    assert (
        bump(Changed("M", "src/chipcast/schema.py", added=("    new_field: int = 0",)))
        == "minor"
    )


def test_an_edited_predictor_is_not_a_patch_unless_replay_is_flat():
    ch = Changed("M", "src/chipcast/predictors/spec_roofline.py", added=("x = 1",))
    assert bump(ch) == "minor"
    assert bump(ch, replay_flat=True) == "patch"


def test_major_becomes_minor_before_1_0_and_stays_major_after():
    promote = Changed(
        "M",
        "src/chipcast/predictors/wave_scaling.py",
        added=('    tier = "default"',),
        removed=('    tier = "candidate"',),
    )
    assert bump(promote) == "minor"
    assert bump(promote, pre_1_0=False) == "major"
    v2 = Changed(
        "M",
        "src/chipcast/schema.py",
        added=('SETTLE_SCHEMA = "chipcast.settlement/v2"',),
    )
    assert bump(v2) == "minor" and bump(v2, pre_1_0=False) == "major"
    demote = Changed(
        "M",
        "src/chipcast/predictors/spec_roofline.py",
        removed=('    tier = "default"',),
    )
    assert bump(demote, pre_1_0=False) == "major"


def test_the_highest_class_wins():
    assert (
        bump(
            Changed("M", "README.md"),
            Changed("M", "src/chipcast/score.py"),
            Changed("M", "cards/h200.yaml"),
        )
        == "minor"
    )


def test_next_version_and_actual_level():
    assert next_version("0.1.0", "patch") == "0.1.1"
    assert next_version("0.1.4", "minor") == "0.2.0"
    assert next_version("0.9.9", "major") == "1.0.0"
    assert (
        actual_level("0.1.0", "0.1.1") == "patch"
        and actual_level("0.1.0", "0.2.0") == "minor"
    )
    assert (
        actual_level("0.1.0", "0.1.2") is None
        and actual_level("0.1.0", "0.1.0") is None
    )
    assert parse_version("10.20.30") == (10, 20, 30)
    with pytest.raises(ValueError):
        parse_version("1.2")
    with pytest.raises(ValueError):
        next_version("0.1.0", "huge")


def test_changelog_entry_sections():
    chs = [
        Changed("A", "src/chipcast/predictors/new_one.py"),
        Changed("M", "cards/h100_sxm.yaml"),
        Changed("A", "research/sources.jsonl"),
    ]
    text = changelog_entry(
        "0.2.0",
        dt.date(2026, 11, 30),
        chs,
        pr=7,
        issue=3,
        sources=[("arxiv:2405.05465", "https://arxiv.org/abs/2405.05465")],
    )
    assert text.startswith("## 0.2.0 (2026-11-30) - PR #7, closes #3\n")
    assert "### Added" in text and "### Changed" in text
    assert "- arxiv:2405.05465: https://arxiv.org/abs/2405.05465" in text
    assert "- No settled-score change." in text
    t2 = changelog_entry(
        "0.2.1",
        dt.date(2026, 12, 1),
        [],
        scores=["- T1 spec_roofline: n 40, MdAPE 12.0% -> 11.5% [9.0%, 14.0%]"],
    )
    assert (
        t2.startswith("## 0.2.1 (2026-12-01)\n")
        and "MdAPE 12.0%" in t2
        and "No settled" not in t2
    )
