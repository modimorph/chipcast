"""The README results table, generated from a ledger report (issue #33).

The README holds one block between two marker lines:

    <!-- results-table:start report=<name> ledger=<ledger commit> -->
    ...table...
    <!-- results-table:end -->

`render_table` builds the table from `reports/<name>.json` as it was at that ledger commit
(`git show <commit>:reports/<name>.json`), so the table is reproducible even after the ledger grows.
`check_readme` returns a problem for every difference between the block and its rendering;
`rewrite_readme` replaces the block body. A hand edit of the table fails the check; the fix is
`chipcast readme-table --write`. Nothing here talks to the network: the ledger commit must be in the
local clone (`git fetch origin ledger`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from chipcast.ledger import LedgerError, show_at
from chipcast.schema import ROUGH_PRIOR_NAMES

START_RE = re.compile(
    r"^<!-- results-table:start report=(?P<report>[A-Za-z0-9._-]+) "
    r"ledger=(?P<sha>[0-9a-f]{7,40}) -->$"
)
END_LINE = "<!-- results-table:end -->"
HEAD = (
    "| tier | predictor | mode | class | kind | instr_match | n | families | "
    "MdAPE [95% interval] | P90 |\n"
    "|---|---|---|---|---|---|---|---|---|---|"
)


class ReadmeTableError(Exception):
    pass


def _pct(x: float) -> str:
    return f"{x:.1f}%"


def render_table(report: dict[str, Any]) -> str:
    """The table for every scored cell except a rough prior (those never reach a tier table)."""
    rows = []
    for c in report["cells"]:
        if (
            c.get("predictor_tier") == "rough_prior"
            or c["predictor"] in ROUGH_PRIOR_NAMES
        ):
            continue
        head = (
            f"| {c['tier']} | {c['predictor']} | {c['transfer_mode']} | {c['class']} | "
            f"{c['kind']} | {c['instr_match']} | {c['n']} | {c['n_families']} |"
        )
        if c["status"] != "ok":
            rows.append(
                f"{head} {c['label']} | |"
            )  # an INSUFFICIENT cell has no number
            continue
        m = c["metrics"]
        lo, hi = m["mdape_ci95_pct"]
        rows.append(
            f"{head} {_pct(m['mdape_pct'])} [{_pct(lo)}, {_pct(hi)}] | {_pct(m['p90_abs_pct'])} |"
        )
    return "\n".join([HEAD, *rows])


def _git_show(repo: Path, ref: str, name: str) -> dict[str, Any]:
    try:
        return json.loads(show_at(repo, ref, f"reports/{name}.json"))
    except LedgerError as e:
        raise ReadmeTableError(f"{e} (run `git fetch origin ledger`)") from e
    except ValueError as e:
        raise ReadmeTableError(f"reports/{name}.json at {ref} is not JSON: {e}") from e


def _block(text: str) -> tuple[list[str], int, int, re.Match[str]]:
    lines = text.split("\n")
    starts = [
        i for i, ln in enumerate(lines) if ln.startswith("<!-- results-table:start")
    ]
    ends = [i for i, ln in enumerate(lines) if ln.strip() == END_LINE]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise ReadmeTableError(
            "README needs exactly one results-table block: a start line "
            "`<!-- results-table:start report=NAME ledger=SHA -->` and then an end line "
            f"`{END_LINE}`"
        )
    m = START_RE.match(lines[starts[0]].strip())
    if m is None:
        raise ReadmeTableError(
            f"malformed results-table start line: {lines[starts[0]]!r}"
        )
    return lines, starts[0], ends[0], m


def _rendered(repo: Path, m: re.Match[str], ref: str | None) -> str:
    return render_table(_git_show(repo, ref or m["sha"], m["report"]))


def check_readme(repo: Path, readme: Path, *, ref: str | None = None) -> list[str]:
    """Problems found (empty = the README table equals the report's rendering)."""
    lines, a, b, m = _block(readme.read_text(encoding="utf-8"))
    want = _rendered(repo, m, ref)
    have = "\n".join(ln.rstrip() for ln in lines[a + 1 : b]).strip("\n")
    if have == want:
        return []
    out = [
        (
            f"the README results table differs from reports/{m['report']}.json at ledger "
            f"commit {m['sha']}; regenerate it with `chipcast readme-table --write`"
        )
    ]
    hl, wl = have.split("\n"), want.split("\n")
    for i in range(max(len(hl), len(wl))):
        h = hl[i] if i < len(hl) else "<missing>"
        w = wl[i] if i < len(wl) else "<missing>"
        if h != w:
            out.append(
                f"first difference at table line {i + 1}: README {h!r} vs report {w!r}"
            )
            break
    return out


def rewrite_readme(repo: Path, readme: Path, *, ref: str | None = None) -> bool:
    """Replace the block body with the rendering. True when the file changed."""
    text = readme.read_text(encoding="utf-8")
    lines, a, b, m = _block(text)
    new = [*lines[: a + 1], "", *_rendered(repo, m, ref).split("\n"), "", *lines[b:]]
    out = "\n".join(new)
    if out == text:
        return False
    readme.write_text(out, encoding="utf-8")
    return True
