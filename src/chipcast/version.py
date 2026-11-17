"""Semver bump from changed paths, and the CHANGELOG entry (v3 section 6.5).

The bump is computed, never chosen: the highest class in the diff wins. Pre-1.0, a change that
would be MAJOR bumps MINOR. `acceptance.py` compares this result with the version change in the
diff. The table (v3 6.5):

- MAJOR (MINOR before 1.0): a schema change that breaks old records (`chipcast.*/v2` appears), a
  change of the default predictor for any tier (a `tier = "default"` line added or removed in a
  predictor file);
- MINOR: a new predictor, a new adapter, a new suite workload, a new card, a scoring metric
  change, an additive schema field, a runner change;
- PATCH: a card field value change, research-only adoptions (`research/`), docs, and a bug fix
  that changes no settled score in replay (`replay_flat=True` for an edited predictor).

Anything not named (tests, gates, CI files) is PATCH. Classification is by path and by the added
and removed lines of the diff, so a text description cannot lower the bump.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

LEVELS = ("patch", "minor", "major")
PREDICTOR_SUPPORT = {
    "base.py",
    "__init__.py",
    "records.py",
    "intervals.py",
    "preconditions.py",
}
SCHEMA_V2 = re.compile(r"chipcast\.[a-z_]+/v([2-9]|\d{2,})")
DEFAULT_TIER = re.compile(r"""tier\s*=\s*["']default["']""")


@dataclass(frozen=True)
class Changed:
    status: str  # A, M, D
    path: str
    added: tuple[str, ...] = ()  # added lines (for schema and predictor files)
    removed: tuple[str, ...] = ()


@dataclass
class Bump:
    level: str  # patch | minor | major
    reasons: list[str] = field(default_factory=list)
    classes: set[str] = field(default_factory=set)


def classify(ch: Changed, *, replay_flat: bool = False) -> tuple[str, str, str]:
    """(path class, level before the pre-1.0 rule, reason) for one changed path."""
    p, a = ch.path, ch.status
    if p.startswith("research/"):
        return "research-only", "patch", f"{p}: research-only"
    if p.startswith("cards/") and p.endswith(".yaml"):
        return (
            ("card", "minor", f"{p}: new card")
            if a == "A"
            else ("card", "patch", f"{p}: card field value change")
        )
    if p.startswith("src/chipcast/predictors/") and p.endswith(".py"):
        name = p.rsplit("/", 1)[-1]
        text = "\n".join(ch.added + ch.removed)
        if DEFAULT_TIER.search(text):
            return "predictor", "major", f"{p}: default-tier line changed"
        if name in PREDICTOR_SUPPORT:
            return "predictor", "minor", f"{p}: predictor support code changed"
        if a == "A":
            return "predictor", "minor", f"{p}: new predictor"
        if replay_flat:
            return (
                "predictor",
                "patch",
                f"{p}: edit with no settled-score change in replay",
            )
        return (
            "predictor",
            "minor",
            f"{p}: predictor edit (score effect unknown, not patch)",
        )
    if p == "src/chipcast/schema.py":
        if any(SCHEMA_V2.search(x) for x in ch.added):
            return (
                "schema",
                "major",
                f"{p}: a /v2 schema string appears (breaks old records)",
            )
        return (
            "schema",
            "minor",
            f"{p}: schema change (additive unless a /v2 string appears)",
        )
    if p.startswith("suites/"):
        return "suite", "minor", f"{p}: suite change"
    if p.startswith("src/chipcast/workloads.py"):
        return "suite", "minor", f"{p}: workload table change"
    if p in ("src/chipcast/score.py", "src/chipcast/report.py"):
        return "scoring", "minor", f"{p}: scoring or report change"
    if p.startswith(("runners/", "bench/")):
        return "runner", "minor", f"{p}: runner or bench change"
    if p.startswith("src/chipcast/") and p.endswith(".py"):
        return "adapter", "minor", f"{p}: library code change"
    if p.endswith(".md") or p.startswith("docs/"):
        return "docs", "patch", f"{p}: docs"
    return "other", "patch", f"{p}: other (tests, gates, CI)"


def compute_bump(
    changed: Iterable[Changed], *, pre_1_0: bool = True, replay_flat: bool = False
) -> Bump:
    """The highest class wins. An empty diff is a patch (nothing to release is the caller's call)."""
    level = 0
    bump = Bump("patch")
    for ch in changed:
        cls, lv, why = classify(ch, replay_flat=replay_flat)
        bump.classes.add(cls)
        idx = LEVELS.index(lv)
        level = max(level, idx)
        if idx >= 1:
            bump.reasons.append(why)
    if pre_1_0 and level == 2:
        bump.reasons.append("pre-1.0: a MAJOR change bumps MINOR")
        level = 1
    bump.level = LEVELS[level]
    return bump


def parse_version(text: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {text!r}")
    return int(m[1]), int(m[2]), int(m[3])


def next_version(current: str, level: str) -> str:
    major, minor, patch = parse_version(current)
    if level == "major":
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    if level == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"unknown level {level!r}")


def actual_level(old: str, new: str) -> str | None:
    """Which level the move old -> new is, or None when it is not a plain bump."""
    for lv in LEVELS:
        if next_version(old, lv) == new:
            return lv
    return None


def changelog_entry(
    version: str,
    date: dt.date,
    changed: Iterable[Changed],
    *,
    pr: int | None = None,
    issue: int | None = None,
    sources: Iterable[tuple[str, str]] = (),
    scores: Iterable[str] = (),
) -> str:
    """`## X.Y.Z (date) - PR #n, closes #m` with Added / Changed / Fixed, Sources and Scores."""
    head = f"## {version} ({date.isoformat()})"
    if pr is not None:
        head += f" - PR #{pr}" + (f", closes #{issue}" if issue is not None else "")
    added: list[str] = []
    changed_l: list[str] = []
    fixed: list[str] = []
    for ch in changed:
        cls, lv, _why = classify(ch)
        line = f"- {ch.path} ({cls})"
        if ch.status == "A":
            added.append(line)
        elif lv == "patch" and cls in ("card", "docs", "research-only"):
            changed_l.append(line)
        elif lv == "patch":
            fixed.append(line)
        else:
            changed_l.append(line)
    out = [head, ""]
    for title, items in (("Added", added), ("Changed", changed_l), ("Fixed", fixed)):
        if items:
            out += [f"### {title}", *sorted(items), ""]
    src = list(sources)
    if src:
        out += ["### Sources", *[f"- {i}: {link}" for i, link in src], ""]
    sc = list(scores)
    out += ["### Scores", *(sc or ["- No settled-score change."]), ""]
    return "\n".join(out)
