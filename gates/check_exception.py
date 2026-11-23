#!/usr/bin/env python3
"""Owner exception for protected paths and the diff budget (DECISIONS 20 Nov 2026).

    python3 -I gates/check_exception.py --root <PR checkout> --base origin/main \
        --repo OWNER/NAME --pr N --sha <head sha> [--status-file out.json]
    python3 -I gates/check_exception.py --root . --base origin/main --sha <sha> \
        --comments-file comments.json --body-file body.md

CI runs the DEFAULT BRANCH's copy of this file against the PR tree as data, so a PR that changes
the rule cannot judge itself. Exit 0 only when there is nothing to waive, or when a comment by
`modimorph` with the exact body `/approve-protected <head sha>` (never edited) exists AND the PR
body declares exactly the protected paths and the line count AND no finding is un-waivable.
It waives only `check_protected` findings and the `check_diff_budget` line count, nothing else.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_diff_budget
import check_protected
from _common import Ctx, GateError, changes, git, numstat
from check_approval import APPROVER, SHA_RE, fetch_comments

COMMAND = "/approve-protected"
FENCE = "```protected-exception"
# Paths that compute or configure a verdict, or feed an un-waivable gate. A PR that changes them
# stays red (a declared red merge). Deleting or renaming away an existing test is never waived.
NEVER_WAIVED = (
    "gates/",
    ".github/",
    "Makefile",
    ".gitleaks.toml",
    "research/sources.jsonl",
)
STATUS_MAX = 140


def owner_grant(
    comments: list[dict], head_sha: str, owner: str = APPROVER
) -> tuple[dict | None, str]:
    """(comment, reason). Only an unedited issue comment by `owner` with the exact body counts."""
    if not SHA_RE.match(head_sha or ""):
        return None, f"head sha {head_sha!r} is not 40 lowercase hex characters"
    want = f"{COMMAND} {head_sha}"
    edited = 0
    for c in comments:
        if (c.get("user") or {}).get("login") != owner:
            continue
        if str(c.get("body", "")).rstrip() != want:
            continue
        if c.get("updated_at") != c.get("created_at"):
            edited += 1
            continue
        return c, f"comment {c.get('id', '?')} by {owner} grants {head_sha[:10]}"
    if edited:
        return None, f"{edited} matching comment(s) were edited; post a new one"
    return None, f"no `{COMMAND} {head_sha[:10]}...` comment by {owner} on this PR"


def parse_declaration(body: str | None) -> tuple[set[str], int | None, list[str]]:
    """(paths, lines, problems) from the one ```protected-exception block of the PR body."""
    lines_in = (body or "").replace("\r\n", "\n").split("\n")
    starts = [i for i, ln in enumerate(lines_in) if ln.strip() == FENCE]
    if not starts:
        return set(), None, ["the PR body has no ```protected-exception block"]
    if len(starts) > 1:
        return (
            set(),
            None,
            ["the PR body has more than one ```protected-exception block"],
        )
    paths: set[str] = set()
    count: int | None = None
    for ln in lines_in[starts[0] + 1 :]:
        s = ln.strip()
        if s == "```":
            return paths, count, []
        if not s:
            continue
        if s.startswith("lines:"):
            try:
                count = int(s.removeprefix("lines:").strip())
            except ValueError:
                return set(), None, [f"bad line count in the declaration: {s!r}"]
        else:
            paths.add(s)
    return set(), None, ["the ```protected-exception block is not closed"]


def finding_path(finding: str) -> str:
    return finding.split(": ", 1)[0]


def never_waived(finding: str) -> bool:
    path = finding_path(finding)
    if any(check_protected.under(path, e) for e in NEVER_WAIVED):
        return True
    test_removed = ": deleted" in finding or "renamed away" in finding
    return path.startswith("tests/") and test_removed


def evaluate(ctx: Ctx, comments: list[dict], body: str | None, head_sha: str) -> dict:
    """The verdict: state (success | pending | failure), problems, notes, waived files, lines."""
    head = git(ctx.root, "rev-parse", "HEAD").strip()
    if head != head_sha:
        return _verdict("failure", [f"checkout is at {head[:10]}, not {head_sha[:10]}"])
    # strict: findings directly, never the build-phase path; a broken list raises (no waiver)
    prot = check_protected.findings(ctx, check_protected.load_list(ctx), changes(ctx))
    budget, _ = check_diff_budget.check(ctx)
    lines = sum(
        a + d
        for a, d, p in numstat(ctx)
        if not p.startswith(check_diff_budget.NOT_COUNTED)
    )
    over = lines > check_diff_budget.MAX_LINES
    deps = [b for b in budget if "dependencies" in b]
    if not prot and not over and not deps:
        return _verdict("success", [], ["nothing to waive"], findings=False)
    problems = [f"never waived: {f}" for f in prot if never_waived(f)]
    problems += [f"never waived: {d}" for d in deps]
    paths = {finding_path(f) for f in prot}
    dpaths, dlines, dprob = parse_declaration(body)
    problems += dprob
    if not dprob:
        if dpaths != paths:
            for p in sorted(paths - dpaths):
                problems.append(f"declaration is missing {p}")
            for p in sorted(dpaths - paths):
                problems.append(f"declaration names {p}, which has no finding")
        if dlines != lines:
            problems.append(f"declaration says lines: {dlines}, the diff has {lines}")
    grant, why = owner_grant(comments, head_sha)
    if problems:
        return _verdict("failure", problems, [why], paths, lines)
    if grant is None:
        return _verdict("pending", [why], [], paths, lines)
    notes = [why] + [f"WAIVED {f}" for f in prot]
    if over:
        notes.append(
            f"WAIVED diff budget: {lines} changed lines (budget {check_diff_budget.MAX_LINES})"
        )
    return _verdict("success", [], notes, paths, lines)


def _verdict(state, problems, notes=(), files=(), lines=0, findings=True) -> dict:
    return {
        "state": state,
        "problems": list(problems),
        "notes": list(notes),
        "files": sorted(files),
        "lines": lines,
        "has_findings": findings,
    }


def description(v: dict, head_sha: str) -> str:
    """The commit-status text (GitHub keeps 140 characters)."""
    short = head_sha[:10]
    if not v["has_findings"]:
        return "no protected change, nothing to waive"
    n, lines = len(v["files"]), v["lines"]
    if v["state"] == "pending":
        return (
            f"waiting for {COMMAND} {short} from {APPROVER} ({n} files, {lines} lines)"
        )
    if v["state"] == "failure":
        return (
            f"not waivable for {short}: {v['problems'][0] if v['problems'] else '?'}"[
                :STATUS_MAX
            ]
        )
    text = f"waived for {short}: {n} files, {lines} lines"
    for i, p in enumerate(v["files"]):
        more = f" (+{n - i} more in the run log)"
        nxt = f"{text}{':' if i == 0 else ','} {p}"
        if len(nxt) + len(more) > STATUS_MAX:
            return text + more
        text = nxt
    return text


def fetch_body(repo: str, pr: int) -> str:
    p = subprocess.run(
        ["gh", "api", f"repos/{repo}/pulls/{pr}", "--jq", '.body // ""'],
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        raise RuntimeError(f"gh api failed: {p.stderr.strip()}")
    return p.stdout


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--sha", required=True)
    ap.add_argument("--repo")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--comments-file", type=Path)
    ap.add_argument("--body-file", type=Path)
    ap.add_argument("--status-file", type=Path)
    a = ap.parse_args(argv)
    ctx = Ctx(root=a.root, base=a.base)
    try:
        if a.comments_file:
            comments = json.loads(a.comments_file.read_text(encoding="utf-8"))
            body = a.body_file.read_text(encoding="utf-8") if a.body_file else ""
        elif a.repo and a.pr:
            comments, body = fetch_comments(a.repo, a.pr), fetch_body(a.repo, a.pr)
        else:
            ap.error("give --comments-file, or --repo and --pr")
        v = evaluate(ctx, comments, body, a.sha)
    except (RuntimeError, ValueError, OSError, GateError) as e:
        v = _verdict("failure", [f"exception check could not run: {e}"])
    for n in v["notes"]:
        print(f"  [check_exception] {n}")
    ok = v["state"] == "success"
    print(("OK   " if ok else "FAIL ") + f"check_exception ({v['state']})")
    for p in v["problems"]:
        print(f"  - {p}")
    if a.status_file:
        out = {k: v[k] for k in ("state", "has_findings", "files", "lines")}
        out["description"] = description(v, a.sha)
        a.status_file.write_text(json.dumps(out), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
