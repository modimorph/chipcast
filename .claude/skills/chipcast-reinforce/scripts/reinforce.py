#!/usr/bin/env python3
"""Helper for `/chipcast-reinforce`, steps 0 to 3 (v3 section 6.3; issue #11).

Every command reads and writes one JSON state file (default `runs/reinforce/state.json`, git-ignored).
The model work (research, same-idea judge, Opus scoring) is done by subagents named in SKILL.md; this
script does the parts that must be exact: preflight, the fingerprint, dedupe against the LIVE
`research/sources.jsonl`, the rank formula, the issue drafts and the run report.

    reinforce.py preflight [--since D] [--max-adopt N] [--dry-run] [--skip-gate --gate-note T]
    reinforce.py fingerprint
    reinforce.py pairs                          judge packet: the same_idea_pairs of sources.jsonl
    reinforce.py dedupe --candidates C.json [--judge J.json]
    reinforce.py plan --scores S.json
    reinforce.py report [--dry-run]             writes research/runs/<date>-<sha>.md and .json
    reinforce.py labels [--dry-run]             creates the labels step 4 needs (never in a dry run)

Rules this script keeps (v3 section 6.2): it never opens an issue, a branch or a PR; it never writes
`research/sources.jsonl` (step 5 does, with the owner's C3 answer); it downloads nothing; with
`--dry-run` it writes nothing outside the state file and `research/runs/`. A run with `--dry-run`
and a run without it differ only in this: the real run appends the not-adopted survivors to
`research/candidates.jsonl`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

import dedupe

DEFAULT_STATE = "runs/reinforce/state.json"
PATH_CLASSES = (
    "research-only",
    "card",
    "predictor",
    "suite",
    "adapter",
    "scoring",
    "runner",
    "docs",
)
EFFORT_WEIGHT = {"S": 1.0, "M": 2.0, "L": 4.0}
FIT_NOW = (0.0, 0.5, 1.0)
EVIDENCE_GRADES = ("metadata", "abstract", "full_text")
NEEDS_OWNER = {
    "gpu": "needs GPU time",
    "download_over_100mb": "needs a download over 100 MB",
    "license": "needs a non-allowlisted license or a new dependency",
    "protected_path": "edits a protected path",
}
LABELS = {
    "reinforce": "0e8a16",
    "needs-owner": "d93f0b",
    **{f"kind:{c}": "ededed" for c in PATH_CLASSES},
}
OPEN_PR_LIMIT = 3
RUN_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})-[0-9a-f]{7}\.md$")
LANGUAGES = ["English", "Chinese", "Japanese", "Korean", "Turkish"]
LANES = [
    "Grok CLI (plan mode)",
    "WebSearch",
    "gh api search/repositories pushed:>SINCE",
    "arXiv listing (cs.AR, cs.DC, cs.PF, cs.LG)",
    "Juejin, Zhihu, Qiita, Zenn, CSDN, Bilibili",
    "version and changelog check of every pinned upstream",
]

Runner = Callable[[list[str]], tuple[int, str]]


def sh(root: Path) -> Runner:
    def run(cmd: list[str]) -> tuple[int, str]:
        try:
            p = subprocess.run(
                cmd,
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=1800,
            )
        except (OSError, subprocess.SubprocessError) as e:
            return 127, str(e)
        return p.returncode, (p.stdout + p.stderr).strip()

    return run


# ------------------------------------------------------------------ state file


def load_state(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


# ------------------------------------------------------------------ step 0: preflight


def last_run_date(root: Path) -> str | None:
    """The date of the newest `research/runs/<date>-<sha7>.md`, or None."""
    runs = root / "research" / "runs"
    dates = sorted(
        m.group(1)
        for f in (runs.iterdir() if runs.is_dir() else [])
        if (m := RUN_FILE.match(f.name))
    )
    return dates[-1] if dates else None


def seed_date(root: Path) -> str | None:
    f = root / "research" / "sources.jsonl"
    if not f.is_file():
        return None
    days = [
        json.loads(x)["added_date"]
        for x in f.read_text(encoding="utf-8").splitlines()
        if x
    ]
    return max(days) if days else None


def preflight(
    root: Path,
    *,
    today: dt.date,
    since: str | None = None,
    max_adopt: int = 3,
    run: Runner | None = None,
    skip_gate: bool = False,
    gate_note: str = "",
) -> dict[str, Any]:
    """Step 0. Reads git and GitHub; the only thing it changes is a fast-forward `git pull`."""
    run = run or sh(root)
    problems: list[str] = []
    rc, branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if rc != 0 or branch != "main":
        problems.append(f"not on main (on {branch!r})")
    rc, dirty = run(["git", "status", "--porcelain"])
    if rc != 0 or dirty:
        problems.append("the work tree is not clean")
    rc, out = run(["git", "pull", "--ff-only"])
    if rc != 0:
        problems.append(f"git pull --ff-only failed: {out[:200]}")
    rc, sha = run(["git", "rev-parse", "HEAD"])
    if rc != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        problems.append("cannot read the base SHA")
        sha = "0" * 40
    if skip_gate:
        gate = f"skipped: {gate_note or 'no note'}"
    else:
        rc, out = run(["make", "gate"])
        gate = "green" if rc == 0 else "red"
        if rc != 0:
            problems.append("make gate is not green: a broken baseline stops the run")
    rc, out = run(["git", "cat-file", "-e", "HEAD:research/PAUSE_REINFORCE"])
    paused = rc == 0
    rc, out = run(
        [
            "gh",
            "pr",
            "list",
            "--label",
            "reinforce",
            "--state",
            "open",
            "--json",
            "number",
        ]
    )
    open_prs: int | None
    try:
        open_prs = len(json.loads(out)) if rc == 0 else None
    except ValueError:
        open_prs = None
    if open_prs is None:
        note = "open reinforce PRs unknown (gh failed): max-adopt forced to 0"
    elif open_prs >= OPEN_PR_LIMIT:
        note = f"{open_prs} reinforce PRs open (limit {OPEN_PR_LIMIT}): max-adopt forced to 0"
    else:
        note = f"{open_prs} reinforce PRs open (limit {OPEN_PR_LIMIT})"
    effective = 0 if open_prs is None or open_prs >= OPEN_PR_LIMIT else max_adopt
    window_from = since or last_run_date(root) or seed_date(root)
    return {
        "ok": not problems,
        "problems": problems,
        "date": today.isoformat(),
        "base_sha": sha,
        "short_sha": sha[:7],
        "gate": gate,
        "window_from": window_from,
        "open_reinforce_prs": open_prs,
        "open_pr_note": note,
        "paused": paused,
        "stop_after_step": 2 if paused else 3,
        "max_adopt_requested": max_adopt,
        "max_adopt": 0 if paused else effective,
    }


# ------------------------------------------------------------------ fingerprint and queries


def fingerprint(root: Path) -> dict[str, Any]:
    import yaml

    from chipcast.schema import ALLOWED_PREDICTORS

    def walk(o: Any, acc: list[dict[str, Any]]) -> None:
        if isinstance(o, dict):
            if "value" in o and "provenance" in o:
                acc.append(o)
            for v in o.values():
                walk(v, acc)

    cards = {}
    for f in sorted((root / "cards").glob("*.yaml")):
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        fields: list[dict[str, Any]] = []
        walk(d, fields)
        cards[d["chip"]] = {
            "arch": d.get("arch"),
            "name": d.get("name"),
            "fields": len(fields),
            "null_values": sum(1 for x in fields if x.get("value") is None),
            "verified": sum(1 for x in fields if x.get("verified") is True),
            "measured": sum(1 for x in fields if x.get("provenance") == "measured"),
        }
    suite: dict[str, int] = {}
    sf = root / "suites" / "v0.yaml"
    if sf.is_file():
        for w in yaml.safe_load(sf.read_text(encoding="utf-8"))["workloads"]:
            suite[w["kind"]] = suite.get(w["kind"], 0) + 1
    upstreams = []
    uf = root / "UPSTREAMS.md"
    if uf.is_file():
        for line in uf.read_text(encoding="utf-8").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            is_row = line.startswith("|") and len(cells) > 2 and cells[0] != "Name"
            if is_row and not set(cells[0]) <= set("-: "):
                upstreams.append(cells[0])
    gaps = root / "research" / "gaps.md"
    return {
        "predictors": sorted(f"{n} ({t})" for n, t in ALLOWED_PREDICTORS),
        "cards": cards,
        "suite_v0_workloads": dict(sorted(suite.items())),
        "pinned_upstreams": len(upstreams),
        "gaps": "research/gaps.md" if gaps.is_file() else "research/gaps.md absent",
    }


PREDICTOR_QUERIES = {
    "spec_roofline": "roofline model GPU kernel time from peak FLOPS and memory bandwidth, {arch}",
    "wave_scaling": "predict kernel time on a GPU you do not own from another GPU (wave scaling, tile level), {arch}",
    "eff_transfer": "transfer measured kernel efficiency between GPU generations, {arch}",
}


def queries(fp: dict[str, Any]) -> list[dict[str, str]]:
    """Queries from the fingerprint (task x chip x layer), not from known names (the owner's rule)."""
    arches = sorted({c["arch"] for c in fp["cards"].values() if c.get("arch")})
    out = []
    for pred, tmpl in PREDICTOR_QUERIES.items():
        for arch in arches:
            out.append({"layer": f"predictor:{pred}", "query": tmpl.format(arch=arch)})
    for kind in fp["suite_v0_workloads"]:
        out.append(
            {
                "layer": f"suite:{kind}",
                "query": f"measured {kind} kernel efficiency on H100 H200 B200 microbenchmark",
            }
        )
    out.append(
        {
            "layer": "cards",
            "query": "vendor technical brief GPU specification dense peak TFLOPS memory bandwidth",
        }
    )
    return out


# ------------------------------------------------------------------ step 2: dedupe


def load_sources(root: Path) -> dict[str, dict[str, Any]]:
    """Resolved `research/sources.jsonl`: last line per id. A withdrawn row still counts as present."""
    f = root / "research" / "sources.jsonl"
    rows = dedupe.read_rows(f) if f.is_file() else []
    return {r["id"]: r for r in rows}


def load_rejected(root: Path) -> dict[str, dict[str, Any]]:
    f = root / "research" / "rejected.jsonl"
    out: dict[str, dict[str, Any]] = {}
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                k = d.get("id") or (dedupe.key(d["link"]) if d.get("link") else None)
                if k:
                    out[k] = d
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def name_hits(text: str, sources: dict[str, dict[str, Any]]) -> list[str]:
    """Ids of `gh:` rows whose repo name (6 or more letters or digits) appears in `text`.

    This is the second signal of `dedupe.same_idea_pairs`: a paper or post about a repo that is
    already listed shares few words with the repo's summary, but it names the repo.
    """
    t = _norm(text)
    out = []
    for i in sources:
        if i.startswith("gh:"):
            name = _norm(i.split("/")[1])
            if len(name) >= 6 and name in t:
                out.append(i)
    return out


def neighbors(
    text: str, sources: dict[str, dict[str, Any]], top: int = 5
) -> list[tuple[str, int]]:
    """The `top` rows closest to `text`: repo-name hits first, then by token_set_ratio."""
    from rapidfuzz import fuzz

    ratio = {
        i: int(fuzz.token_set_ratio(text, r["summary"])) for i, r in sources.items()
    }
    hits = name_hits(text, sources)
    rest = sorted((i for i in ratio if i not in hits), key=lambda i: (-ratio[i], i))
    return [(i, ratio[i]) for i in [*sorted(hits), *rest][:top]]


def dedupe_candidates(
    root: Path,
    candidates: list[dict[str, Any]],
    judge: dict[str, Any] | None = None,
    threshold: int = 55,
) -> dict[str, Any]:
    """Step 2: exact keys, then idea neighbors, then the judge's verdict. Nothing is deleted.

    A candidate needs `title`, `link`, `summary`, `opened` (true) and `evidence_grade`; one that was
    not opened is dropped (Grok invented URLs in round 1). `judge["candidates"][key]` is
    `{"verdict": "same"|"different"|"unsure", "matched": id, "why": text}` (the Sonnet judge).
    """
    judge_c = (judge or {}).get("candidates", {})
    sources = load_sources(root)
    rejected = load_rejected(root)
    seen_here: dict[str, str] = {}
    rows = []
    counts = {"found": 0, "opened": 0, "exact_dup": 0, "idea_dup": 0, "new": 0}
    for c in candidates:
        counts["found"] += 1
        k = dedupe.key(c["link"])
        r: dict[str, Any] = {
            "id": k,
            "title": c.get("title", ""),
            "link": c["link"],
            "summary": c.get("summary", ""),
            "year": c.get("year"),
            "label": c.get("label"),
            "language": c.get("language"),
            "evidence_grade": c.get("evidence_grade"),
            "neighbors": [],
            "name_hits": [],
            "matched": None,
            "flags": [],
        }
        if not c.get("opened") or c.get("evidence_grade") not in EVIDENCE_GRADES:
            r["verdict"] = "dropped-unopened"
            rows.append(r)
            continue
        counts["opened"] += 1
        if k in sources:
            r.update(verdict="exact-dup", matched=k)
            if sources[k]["status"] == "withdrawn":
                r["flags"].append("withdrawn row counts as present")
            counts["exact_dup"] += 1
            rows.append(r)
            continue
        if k in seen_here:
            r.update(verdict="exact-dup", matched=seen_here[k])
            r["flags"].append("same key twice in this run")
            counts["exact_dup"] += 1
            rows.append(r)
            continue
        seen_here[k] = k
        text = f"{r['title']}. {r['summary']}"
        r["neighbors"] = neighbors(text, sources)
        r["name_hits"] = name_hits(text, sources)
        if k in rejected and not c.get("new_evidence"):
            r["flags"].append(f"rejected before: {rejected[k].get('reason', '?')}")
            r["verdict"] = "rejected-before"
            rows.append(r)
            continue
        if k in rejected:
            r["flags"].append("rejected before, new evidence given")
        top = r["neighbors"][0][1] if r["neighbors"] else 0
        if r["name_hits"]:
            r["flags"].append(f"names an existing repo: {', '.join(r['name_hits'])}")
        j = judge_c.get(k)
        if j is None:
            r["verdict"] = (
                "needs-judge" if top >= threshold or r["name_hits"] else "new"
            )
        elif j["verdict"] == "same":
            r.update(verdict="idea-dup", matched=j.get("matched"))
            r["flags"].append(f"judge: {j.get('why', '')}")
            counts["idea_dup"] += 1
            rows.append(r)
            continue
        elif j["verdict"] == "unsure":
            r["verdict"] = "possible_dup"
            r["matched"] = j.get("matched")
            r["flags"].append(f"judge unsure: {j.get('why', '')}")
        else:
            r["verdict"] = "new"
        counts["new"] += 1
        rows.append(r)
    return {"counts": counts, "threshold": threshold, "candidates": rows}


def pairs_packet(root: Path, threshold: int = 55) -> list[dict[str, Any]]:
    """The same_idea_pairs of the live file, with both summaries, for the Sonnet judge."""
    src = load_sources(root)
    out = []
    for a, b, sig in dedupe.same_idea_pairs(list(src.values()), threshold):
        out.append(
            {
                "a": a,
                "b": b,
                "signal": sig,
                "a_summary": src[a]["summary"],
                "b_summary": src[b]["summary"],
            }
        )
    return out


# ------------------------------------------------------------------ step 3: rank and plan


def rank_value(s: dict[str, Any], possible_dup: bool) -> float:
    base = s["score"] * s["fit_now"] / EFFORT_WEIGHT[s["effort"]]
    return round(base * (0.5 if possible_dup else 1.0), 4)


def validate_score(key: str, s: dict[str, Any]) -> None:
    if s.get("path_class") not in PATH_CLASSES:
        raise ValueError(
            f"{key}: path_class {s.get('path_class')!r} not in {PATH_CLASSES}"
        )
    if s.get("effort") not in EFFORT_WEIGHT:
        raise ValueError(f"{key}: effort must be one of S, M, L")
    if s.get("fit_now") not in FIT_NOW:
        raise ValueError(f"{key}: fit_now must be one of {FIT_NOW}")
    if not isinstance(s.get("score"), int) or not 0 <= s["score"] <= 100:
        raise ValueError(f"{key}: score must be an integer 0-100")
    bad = set(s.get("needs", [])) - set(NEEDS_OWNER)
    if bad:
        raise ValueError(f"{key}: unknown needs {sorted(bad)}")


def issue_title(text: str) -> str:
    t = " ".join(text.split())
    return t if len(t) <= 70 else t[:67].rstrip() + "..."


def issue_draft(c: dict[str, Any], s: dict[str, Any], rank: float) -> dict[str, Any]:
    p = s.get("proposal", {})
    needs = [NEEDS_OWNER[n] for n in s.get("needs", [])]
    labels = [f"kind:{s['path_class']}", "reinforce"] + (
        ["needs-owner"] if needs else []
    )
    notes = []
    if s["path_class"] == "card" and s.get("card_single_source"):
        notes.append(
            "Only one primary source: the value stays null or `verified: false` until a second "
            "independent primary source exists."
        )
    body = "\n".join(
        [
            "## Problem",
            p.get("problem", "(not given)"),
            "",
            "## Finding",
            f"- Link: {c['link']}",
            f"- Evidence grade: {c['evidence_grade']}",
            f"- Score {s['score']}, fit_now {s['fit_now']}, effort {s['effort']}, rank {rank}",
            f"- Dedupe key: `{c['id']}`",
            "",
            "## Proposed change",
            f"- Target files: {', '.join(p.get('target_files', [])) or '(not given)'}",
            f"- Change: {p.get('change', '(not given)')}",
            f"- Expected replay effect: {p.get('expected_replay_effect', '(not given)')}",
            *([f"- Stops at the issue: {'; '.join(needs)}"] if needs else []),
            *[f"- Note: {n}" for n in notes],
            "",
            "## Proving test",
            p.get("proving_test", "(not given)"),
            "",
            "## Path class",
            s["path_class"],
        ]
    )
    return {
        "title": issue_title(s.get("title") or c["title"]),
        "labels": labels,
        "body": body,
        "stops_at": "issue" if needs else "draft PR",
        "dedupe_search": [
            f'gh issue list --state all --limit 100 --search "{" ".join(c["title"].split()[:3])} in:title,body"',
            *[
                f'gh issue list --state all --limit 100 --search "{t} in:body"'
                for t in p.get("target_files", [])
            ],
            f'gh issue list --state all --limit 100 --search "{c["id"]} in:body"',
        ],
    }


def plan(dd: dict[str, Any], scores: dict[str, Any], max_adopt: int) -> dict[str, Any]:
    """Step 3: rank = score x fit_now / effort_weight (half for `possible_dup`); proposals for the top
    `max_adopt`; every other survivor becomes a `candidates.jsonl` line (never adopted by this run)."""
    ranked, dropped, unscored = [], [], []
    for c in dd["candidates"]:
        if c["verdict"] not in ("new", "possible_dup", "needs-judge"):
            continue
        s = scores.get(c["id"])
        if s is None:
            unscored.append(c["id"])
            continue
        validate_score(c["id"], s)
        if s.get("makes_rough_prior_default"):
            dropped.append(
                {
                    "id": c["id"],
                    "why": "a rough_prior predictor as a default is invalid by schema",
                }
            )
            continue
        dupe = c["verdict"] == "possible_dup"
        sc = dict(s)
        if s["path_class"] == "card":
            sc["card_single_source"] = len(set(s.get("card_sources", []))) < 2
        ranked.append({"c": c, "s": sc, "rank": rank_value(sc, dupe)})
    ranked.sort(key=lambda r: (-r["rank"], r["c"]["id"]))
    proposals, rest = [], []
    for r in ranked:
        can = r["s"]["fit_now"] > 0 and len(proposals) < max_adopt
        (proposals if can else rest).append(r)
    return {
        "max_adopt": max_adopt,
        "ranking": [
            {
                "id": r["c"]["id"],
                "title": r["c"]["title"],
                "verdict": r["c"]["verdict"],
                "score": r["s"]["score"],
                "fit_now": r["s"]["fit_now"],
                "effort": r["s"]["effort"],
                "path_class": r["s"]["path_class"],
                "rank": r["rank"],
            }
            for r in ranked
        ],
        "dropped": dropped,
        "unscored": unscored,
        "issues": [
            issue_draft(r["c"], r["s"], r["rank"]) | {"id": r["c"]["id"]}
            for r in proposals
        ],
        "candidates_lines": [
            {
                "id": r["c"]["id"],
                "link": r["c"]["link"],
                "title": r["c"]["title"],
                "score": r["s"]["score"],
                "rank": r["rank"],
                "path_class": r["s"]["path_class"],
                "reason": "fit_now 0" if r["s"]["fit_now"] == 0 else "over --max-adopt",
            }
            for r in rest
        ],
    }


# ------------------------------------------------------------------ the report


def md_cell(s: Any) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def render_report(state: dict[str, Any], dry_run: bool) -> str:
    pf, fp = state["preflight"], state.get("fingerprint", {})
    dd, pl = state.get("dedupe"), state.get("plan")
    L: list[str] = []
    a = L.append
    mode = (
        "DRY RUN: steps 0-3 only, no issue, no branch, no PR"
        if dry_run
        else "steps 0-3"
    )
    a(f"# chipcast-reinforce run {pf['date']}-{pf['short_sha']} ({mode})")
    a("")
    would = len(pl["issues"]) if pl else 0
    a(
        f"Summary: base `{pf['base_sha']}`, window {pf['window_from']} to {pf['date']}; "
        f"{dd['counts']['found'] if dd else 0} candidates found, "
        f"{dd['counts']['new'] if dd else 0} new after dedupe; it **would open {would} issue(s)**."
    )
    a("")
    a("## Step 0: preflight")
    a(f"- Gate at the base SHA: {pf['gate']}")
    a(f"- Review queue: {pf['open_pr_note']}")
    a(
        f"- Kill switch `research/PAUSE_REINFORCE`: {'present, stop after step 2' if pf['paused'] else 'absent'}"
    )
    a(
        f"- `--max-adopt` requested {pf['max_adopt_requested']}, effective {pf['max_adopt']}"
    )
    if pf["problems"]:
        a(f"- Problems: {'; '.join(pf['problems'])}")
    a("")
    a("## Fingerprint")
    if fp:
        a(f"- Predictors: {', '.join(fp['predictors'])}")
        for chip, c in fp["cards"].items():
            a(
                f"- Card {chip} ({c['arch']}): {c['fields']} fields, {c['null_values']} null, "
                f"{c['verified']} verified, {c['measured']} measured"
            )
        a(f"- Suite v0 workloads: {json.dumps(fp['suite_v0_workloads'])}")
        a(f"- Pinned upstreams: {fp['pinned_upstreams']}; gaps: {fp['gaps']}")
    a("")
    a("## Step 1: research")
    r = state.get("research", {})
    a(f"- Languages: {', '.join(LANGUAGES)}")
    a("- Lanes run (every other lane is listed as not run):")
    for lane in r.get("lanes", []):
        a(
            f"  - {lane['lane']}: {md_cell(lane['query'])} -> {lane['results']} result(s) ({lane['status']})"
        )
    a(f"- Lanes not run: {', '.join(r.get('lanes_not_run', [])) or 'none'}")
    if r.get("note"):
        a(f"- Note: {r['note']}")
    a("")
    if dd:
        c = dd["counts"]
        a("## Step 2: dedupe against research/sources.jsonl at the base SHA")
        a(
            f"Counts: found {c['found']} / opened {c['opened']} / exact-dup {c['exact_dup']} / "
            f"idea-dup {c['idea_dup']} / new {c['new']}."
        )
        a("")
        a("| Candidate | Key | Verdict | Matched | Top neighbor | Flags |")
        a("|---|---|---|---|---|---|")
        for x in dd["candidates"]:
            nb = (
                f"{x['neighbors'][0][0]} ({x['neighbors'][0][1]})"
                if x["neighbors"]
                else ""
            )
            a(
                f"| {md_cell(x['title'])} | `{x['id']}` | {x['verdict']} | {md_cell(x['matched'] or '')} "
                f"| {md_cell(nb)} | {md_cell('; '.join(x['flags']))} |"
            )
        a("")
    pairs = state.get("pairs")
    if pairs is not None:
        a("## same_idea_pairs of the live sources.jsonl")
        n_same = sum(1 for p in pairs if p.get("verdict") == "same")
        a(
            f"{len(pairs)} candidate pairs from `dedupe.py --self-test`, judged by the Sonnet same-idea "
            f"judge: {n_same} same idea, nothing deleted from the file."
        )
        a("")
        a("| A | B | Signal | Verdict | Why |")
        a("|---|---|---|---|---|")
        for p in pairs:
            a(
                f"| `{p['a']}` | `{p['b']}` | {md_cell(p['signal'])} | {p.get('verdict', 'unjudged')} "
                f"| {md_cell(p.get('why', ''))} |"
            )
        a("")
    if pl:
        a("## Step 3: rank and plan")
        a(
            f"rank = score x fit_now / effort_weight (S 1, M 2, L 4; half for `possible_dup`). Max adopt {pl['max_adopt']}."
        )
        a("")
        a("| Rank | Candidate | Score | fit_now | Effort | Path class |")
        a("|---|---|---|---|---|---|")
        for x in pl["ranking"]:
            a(
                f"| {x['rank']} | {md_cell(x['title'])} | {x['score']} | {x['fit_now']} | "
                f"{x['effort']} | {x['path_class']} |"
            )
        for d in pl["dropped"]:
            a(f"- Dropped `{d['id']}`: {d['why']}")
        for u in pl["unscored"]:
            a(f"- Unscored `{u}` (no Opus score given)")
        a("")
        a("## Issues this run would open (none were opened)")
        if not pl["issues"]:
            a("None.")
        for i in pl["issues"]:
            a("")
            a(f"### {i['title']}")
            a(f"Labels: {', '.join(i['labels'])}. Would stop at: {i['stops_at']}.")
            a("Dedupe searches step 4 would run first (not run in a dry run):")
            for q in i["dedupe_search"]:
                a(f"- `{q}`")
            a("")
            a("```markdown")
            a(i["body"])
            a("```")
        a("")
        a(
            "## candidates.jsonl lines this run would append"
            + (" (not written in a dry run)" if dry_run else "")
        )
        if not pl["candidates_lines"]:
            a("None.")
        for cl in pl["candidates_lines"]:
            a(f"- `{json.dumps(cl, ensure_ascii=False, sort_keys=True)}`")
        a("")
    a("## What this run did not do")
    a(
        "- No issue, branch or PR; no label created; no `adopted` line in `research/sources.jsonl` (decision C3 is open)."
    )
    a("- No money spent, no model on the Mac, no download over 100 MB.")
    return "\n".join(L) + "\n"


def write_report(root: Path, state: dict[str, Any], dry_run: bool) -> tuple[Path, Path]:
    pf = state["preflight"]
    out = root / "research" / "runs"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{pf['date']}-{pf['short_sha']}"
    md, js = out / f"{stem}.md", out / f"{stem}.json"
    md.write_text(render_report(state, dry_run), encoding="utf-8")
    js.write_text(
        json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if not dry_run and state.get("plan"):
        lines = state["plan"]["candidates_lines"]
        if lines:
            with (root / "research" / "candidates.jsonl").open(
                "a", encoding="utf-8"
            ) as fh:
                for cl in lines:
                    fh.write(
                        json.dumps(
                            cl | {"source_run": stem},
                            ensure_ascii=False,
                            sort_keys=True,
                        )
                        + "\n"
                    )
    return md, js


def ensure_labels(run: Runner, dry_run: bool) -> list[str]:
    """Create the labels step 4 needs. A dry run only lists what is missing."""
    rc, out = run(["gh", "label", "list", "--limit", "200", "--json", "name"])
    have = {x["name"] for x in json.loads(out)} if rc == 0 else set()
    missing = [n for n in LABELS if n not in have]
    if not dry_run:
        for n in missing:
            run(["gh", "label", "create", n, "--color", LABELS[n]])
    return missing


# ------------------------------------------------------------------ command line


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "cmd",
        choices=[
            "preflight",
            "fingerprint",
            "pairs",
            "dedupe",
            "plan",
            "report",
            "labels",
        ],
    )
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--since")
    ap.add_argument("--max-adopt", type=int, default=3)
    ap.add_argument("--focus", choices=["kernel", "serving", "cards", "method"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-gate", action="store_true")
    ap.add_argument("--gate-note", default="")
    ap.add_argument("--candidates")
    ap.add_argument("--judge")
    ap.add_argument("--scores")
    ap.add_argument("--today", help="YYYY-MM-DD (for tests); default: today")
    a = ap.parse_args(argv)
    root = Path(a.root)
    state_path = root / a.state if not Path(a.state).is_absolute() else Path(a.state)
    state = load_state(state_path)
    if a.cmd == "preflight":
        today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
        state = {
            "preflight": preflight(
                root,
                today=today,
                since=a.since,
                max_adopt=a.max_adopt,
                skip_gate=a.skip_gate,
                gate_note=a.gate_note,
            ),
            "focus": a.focus,
            "dry_run": a.dry_run,
        }
        save_state(state_path, state)
        print(json.dumps(state["preflight"], indent=2, ensure_ascii=False))
        return 0 if state["preflight"]["ok"] else 1
    if "preflight" not in state:
        print("run `preflight` first", file=sys.stderr)
        return 2
    if a.cmd == "fingerprint":
        state["fingerprint"] = fingerprint(root)
        state["queries"] = queries(state["fingerprint"])
        save_state(state_path, state)
        print(
            json.dumps(
                {
                    "fingerprint": state["fingerprint"],
                    "queries": state["queries"],
                    "lanes": LANES,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    elif a.cmd == "pairs":
        state["pairs"] = pairs_packet(root)
        if a.judge:
            verdicts = json.loads(Path(a.judge).read_text(encoding="utf-8")).get(
                "pairs", {}
            )
            for p in state["pairs"]:
                v = verdicts.get(f"{p['a']}|{p['b']}")
                if v:
                    p.update(verdict=v["verdict"], why=v.get("why", ""))
        save_state(state_path, state)
        print(
            f"{len(state['pairs'])} pairs; judged: {sum(1 for p in state['pairs'] if 'verdict' in p)}"
        )
    elif a.cmd == "dedupe":
        data = json.loads(Path(a.candidates).read_text(encoding="utf-8"))
        judge = (
            json.loads(Path(a.judge).read_text(encoding="utf-8")) if a.judge else None
        )
        state["research"] = {
            k: data.get(k) for k in ("lanes", "lanes_not_run", "note") if k in data
        }
        state["dedupe"] = dedupe_candidates(root, data["candidates"], judge)
        save_state(state_path, state)
        print(json.dumps(state["dedupe"]["counts"]))
    elif a.cmd == "plan":
        if state["preflight"]["paused"]:
            print("research/PAUSE_REINFORCE exists: the run stops after step 2")
            return 0
        scores = json.loads(Path(a.scores).read_text(encoding="utf-8"))
        state["plan"] = plan(state["dedupe"], scores, state["preflight"]["max_adopt"])
        save_state(state_path, state)
        print(
            f"ranked {len(state['plan']['ranking'])}, issues drafted {len(state['plan']['issues'])}"
        )
    elif a.cmd == "report":
        md, js = write_report(root, state, a.dry_run or bool(state.get("dry_run")))
        print(md.relative_to(root), js.relative_to(root))
    elif a.cmd == "labels":
        missing = ensure_labels(sh(root), a.dry_run)
        print(
            ("would create: " if a.dry_run else "created: ")
            + ", ".join(missing or ["nothing"])
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
