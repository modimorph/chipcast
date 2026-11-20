"""Issue #11 / S16: the helper of `/chipcast-reinforce` (steps 0-3 and the dry-run report)."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from chipcast.schema import SourceRow

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude/skills/chipcast-reinforce/scripts/reinforce.py"
spec = importlib.util.spec_from_file_location("i11_reinforce", SCRIPT)
rf = importlib.util.module_from_spec(spec)
sys.modules["i11_reinforce"] = rf
spec.loader.exec_module(rf)
SHA = "c80ed21" + "0" * 33
TODAY = dt.date(2026, 11, 20)


# ------------------------------------------------------------------ helpers


def fake_runner(*, branch="main", dirty="", gate=0, prs="[]", pause=1, pull=0):
    calls: list[list[str]] = []

    def run(cmd: list[str]) -> tuple[int, str]:
        calls.append(cmd)
        if cmd[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            return 0, branch
        if cmd[:2] == ["git", "status"]:
            return 0, dirty
        if cmd[:2] == ["git", "pull"]:
            return pull, "x"
        if cmd[:2] == ["git", "rev-parse"]:
            return 0, SHA
        if cmd[:2] == ["make", "gate"]:
            return gate, "out"
        if cmd[:2] == ["git", "cat-file"]:
            return pause, ""
        if cmd[:3] == ["gh", "pr", "list"]:
            return (0, prs) if prs is not None else (1, "boom")
        if cmd[:3] == ["gh", "label", "list"]:
            return 0, json.dumps([{"name": "reinforce"}])
        return 0, ""

    run.calls = calls
    return run


def src_row(i: int, summary: str, link: str | None = None, status="seed") -> str:
    return SourceRow(
        id=f"arxiv:2405.{i:05d}",
        score=90,
        summary=summary,
        year=2024,
        label="paper",
        language="English",
        link=link or f"https://arxiv.org/abs/2405.{i:05d}",
        status=status,
        added_date="2026-11-17",
        source_run="seed-2026-11-17",
    ).to_line()


def root_with(tmp_path: Path, *lines: str) -> Path:
    (tmp_path / "research").mkdir(exist_ok=True)
    (tmp_path / "research" / "sources.jsonl").write_text(
        "".join(x + "\n" for x in lines), encoding="utf-8"
    )
    return tmp_path


def cand(link, title="A new thing", summary="completely unrelated words", **over):
    return {
        "title": title,
        "link": link,
        "summary": summary,
        "opened": True,
        "evidence_grade": "abstract",
        **over,
    }


# ------------------------------------------------------------------ step 0


def pf(tmp_path, **kw):
    run = kw.pop("run", fake_runner())
    return rf.preflight(root_with(tmp_path), today=TODAY, run=run, **kw)


def test_preflight_ok_on_a_clean_green_main(tmp_path):
    r = pf(tmp_path)
    assert r["ok"] and r["problems"] == [] and r["gate"] == "green"
    assert r["short_sha"] == "c80ed21" and r["max_adopt"] == 3
    assert r["stop_after_step"] == 3 and r["window_from"] is None


@pytest.mark.parametrize(
    ("kw", "text"),
    [
        ({"branch": "other"}, "not on main"),
        ({"dirty": " M x"}, "not clean"),
        ({"gate": 2}, "make gate is not green"),
        ({"pull": 1}, "pull"),
    ],
)
def test_preflight_stops_on_each_broken_baseline(tmp_path, kw, text):
    r = pf(tmp_path, run=fake_runner(**kw))
    assert not r["ok"] and any(text in p for p in r["problems"])


def test_skip_gate_never_runs_make_and_says_so(tmp_path):
    run = fake_runner()
    r = pf(tmp_path, run=run, skip_gate=True, gate_note="gate-build green at c80ed21")
    assert ["make", "gate"] not in run.calls
    assert r["gate"] == "skipped: gate-build green at c80ed21"


def test_three_open_reinforce_prs_force_max_adopt_zero(tmp_path):
    prs = json.dumps([{"number": n} for n in (1, 2, 3)])
    r = pf(tmp_path, run=fake_runner(prs=prs))
    assert r["open_reinforce_prs"] == 3 and r["max_adopt"] == 0
    r2 = pf(tmp_path, run=fake_runner(prs=json.dumps([{"number": 1}])))
    assert r2["max_adopt"] == 3


def test_unknown_pr_count_fails_closed(tmp_path):
    r = pf(tmp_path, run=fake_runner(prs=None))
    assert r["open_reinforce_prs"] is None and r["max_adopt"] == 0
    assert "unknown" in r["open_pr_note"]


def test_pause_file_stops_after_step_two(tmp_path):
    r = pf(tmp_path, run=fake_runner(pause=0))
    assert r["paused"] and r["stop_after_step"] == 2 and r["max_adopt"] == 0


def test_window_starts_at_the_last_run_report_else_the_seed_date(tmp_path):
    root = root_with(tmp_path, src_row(1, "s"))
    assert rf.last_run_date(root) is None
    assert (
        rf.preflight(root, today=TODAY, run=fake_runner())["window_from"]
        == "2026-11-17"
    )
    runs = root / "research" / "runs"
    runs.mkdir()
    for n in (
        "2026-11-18-abc1234.md",
        "2026-11-19-abc1235.md",
        "2026-11-19-abc1235.json",
        "x.md",
    ):
        (runs / n).write_text("x")
    assert rf.last_run_date(root) == "2026-11-19"
    r = rf.preflight(root, today=TODAY, run=fake_runner(), since="2026-01-01")
    assert r["window_from"] == "2026-01-01"


# ------------------------------------------------------------------ fingerprint


def test_fingerprint_and_queries_of_the_real_tree():
    fp = rf.fingerprint(ROOT)
    assert "wave_scaling (candidate)" in fp["predictors"]
    assert {"h100_sxm", "h200", "b200", "b300", "rtx4090"} <= set(fp["cards"])
    assert fp["suite_v0_workloads"]["gemm"] == 41
    qs = rf.queries(fp)
    assert qs == rf.queries(fp) and len({q["query"] for q in qs}) == len(qs) >= 10
    assert any("sm_90" in q["query"] for q in qs)


# ------------------------------------------------------------------ step 2


def test_dedupe_exact_unopened_batch_and_withdrawn(tmp_path):
    root = root_with(
        tmp_path,
        src_row(1, "alpha beta gamma"),
        src_row(2, "delta", status="seed"),
        src_row(2, "delta", status="withdrawn"),
    )
    dd = rf.dedupe_candidates(
        root,
        [
            cand("https://arxiv.org/pdf/2405.00001v3"),  # same arXiv id, other form
            cand("https://arxiv.org/abs/2405.00002"),  # withdrawn row still counts
            cand("https://example.org/x", opened=False),
            {**cand("https://example.org/y"), "evidence_grade": "snippet"},
            cand("https://example.org/n"),
            cand("https://example.org/n/"),  # same key twice in one run
        ],
    )
    v = [c["verdict"] for c in dd["candidates"]]
    assert v == [
        "exact-dup",
        "exact-dup",
        "dropped-unopened",
        "dropped-unopened",
        "new",
        "exact-dup",
    ]
    assert dd["candidates"][0]["matched"] == "arxiv:2405.00001"
    assert "withdrawn" in dd["candidates"][1]["flags"][0]
    assert dd["counts"] == {
        "found": 6,
        "opened": 4,
        "exact_dup": 3,
        "idea_dup": 0,
        "new": 1,
    }


def test_dedupe_judge_verdicts_and_neighbors(tmp_path):
    summary = "a simulator for llm inference latency on gpus"
    root = root_with(tmp_path, src_row(1, summary))
    cs = [
        cand("https://example.org/a", summary=summary + " blog"),
        cand("https://example.org/b", summary=summary + " maybe"),
        cand("https://example.org/c", summary=summary + " different"),
        cand("https://example.org/d", summary=summary + " unjudged"),
        cand("https://example.org/e", summary="quantum cooking recipes"),
    ]
    keys = [rf.dedupe.key(c["link"]) for c in cs]
    judge = {
        "candidates": {
            keys[0]: {"verdict": "same", "matched": "arxiv:2405.00001", "why": "blog"},
            keys[1]: {"verdict": "unsure", "matched": "arxiv:2405.00001", "why": "?"},
            keys[2]: {"verdict": "different", "why": "other"},
        }
    }
    dd = rf.dedupe_candidates(root, cs, judge)
    assert [c["verdict"] for c in dd["candidates"]] == [
        "idea-dup",
        "possible_dup",
        "new",
        "needs-judge",
        "new",
    ]
    assert dd["candidates"][0]["neighbors"][0][0] == "arxiv:2405.00001"
    # possible_dup and needs-judge are kept, so they count as new
    assert dd["counts"]["idea_dup"] == 1 and dd["counts"]["new"] == 4


def test_rejected_candidates_come_back_only_with_new_evidence(tmp_path):
    root = root_with(tmp_path, src_row(1, "s"))
    link = "https://example.org/rej"
    (root / "research" / "rejected.jsonl").write_text(
        json.dumps({"link": link, "reason": "gate failed twice"}) + "\n"
    )
    a = rf.dedupe_candidates(root, [cand(link)])["candidates"][0]
    assert a["verdict"] == "rejected-before" and "gate failed" in a["flags"][0]
    b = rf.dedupe_candidates(root, [cand(link, new_evidence="v2 released")])[
        "candidates"
    ][0]
    assert b["verdict"] == "new" and "new evidence" in b["flags"][0]


def test_the_61_same_idea_pairs_of_the_real_file():
    pairs = rf.pairs_packet(ROOT)
    assert len(pairs) == 61
    assert all(p["a_summary"] and p["b_summary"] and p["signal"] for p in pairs)


# ------------------------------------------------------------------ step 3


def dd_of(*ids_verdicts):
    return {
        "counts": {"found": 0, "opened": 0, "exact_dup": 0, "idea_dup": 0, "new": 0},
        "candidates": [
            {
                "id": i,
                "title": f"T {i}",
                "link": f"https://e.org/{i}",
                "verdict": v,
                "evidence_grade": "full_text",
                "neighbors": [],
                "matched": None,
                "flags": [],
            }
            for i, v in ids_verdicts
        ],
    }


def sc(score=80, fit=1.0, effort="S", cls="docs", **over):
    return {"score": score, "fit_now": fit, "effort": effort, "path_class": cls, **over}


def test_rank_formula_and_half_rank_for_possible_dup():
    assert rf.rank_value(sc(80, 1.0, "S"), False) == 80.0
    assert rf.rank_value(sc(80, 0.5, "M"), False) == 20.0
    assert rf.rank_value(sc(80, 1.0, "L"), True) == 10.0


def test_plan_orders_by_rank_and_adopts_at_most_max_adopt():
    dd = dd_of(
        ("a", "new"),
        ("b", "new"),
        ("c", "possible_dup"),
        ("d", "new"),
        ("e", "exact-dup"),
    )
    scores = {
        "a": sc(60, 1.0, "S"),  # 60
        "b": sc(90, 1.0, "L"),  # 22.5
        "c": sc(100, 1.0, "S"),  # 100 halved = 50
        "d": sc(99, 0.0, "S"),  # fit_now 0: never a proposal
    }
    p = rf.plan(dd, scores, max_adopt=2)
    assert [r["id"] for r in p["ranking"]] == ["a", "c", "b", "d"]
    assert [i["id"] for i in p["issues"]] == ["a", "c"]
    assert [x["id"] for x in p["candidates_lines"]] == ["b", "d"]
    assert p["candidates_lines"][1]["reason"] == "fit_now 0"
    p0 = rf.plan(dd, scores, max_adopt=0)
    assert p0["issues"] == [] and len(p0["candidates_lines"]) == 4


def test_plan_rejects_bad_scores_and_unscored_survivors_are_listed():
    dd = dd_of(("a", "new"), ("b", "new"))
    with pytest.raises(ValueError, match="path_class"):
        rf.plan(dd, {"a": sc(cls="nope"), "b": sc()}, 3)
    with pytest.raises(ValueError, match="effort"):
        rf.plan(dd, {"a": sc(effort="XL"), "b": sc()}, 3)
    with pytest.raises(ValueError, match="needs"):
        rf.plan(dd, {"a": sc(needs=["magic"]), "b": sc()}, 3)
    assert rf.plan(dd, {"a": sc()}, 3)["unscored"] == ["b"]


def test_a_rough_prior_default_is_dropped_by_schema():
    p = rf.plan(
        dd_of(("a", "new")),
        {"a": sc(cls="predictor", makes_rough_prior_default=True)},
        3,
    )
    assert p["ranking"] == [] and "invalid by schema" in p["dropped"][0]["why"]


def test_needs_owner_proposal_stops_at_the_issue_and_a_card_needs_two_sources():
    scores = {
        "a": sc(
            cls="predictor", needs=["gpu", "protected_path"], proposal={"change": "x"}
        ),
        "b": sc(cls="card", card_sources=["https://v.com/a"]),
        "c": sc(cls="card", card_sources=["https://v.com/a", "https://w.com/b"]),
    }
    p = rf.plan(dd_of(("a", "new"), ("b", "new"), ("c", "new")), scores, 3)
    by = {i["id"]: i for i in p["issues"]}
    assert by["a"]["stops_at"] == "issue" and "needs-owner" in by["a"]["labels"]
    assert "needs GPU time" in by["a"]["body"]
    assert (
        by["b"]["stops_at"] == "draft PR"
        and "Only one primary source" in by["b"]["body"]
    )
    assert "Only one primary source" not in by["c"]["body"]
    for i in p["issues"]:
        assert (
            "reinforce" in i["labels"]
            and f"kind:{'predictor' if i['id'] == 'a' else 'card'}" in i["labels"]
        )
        for sec in (
            "## Problem",
            "## Finding",
            "## Proposed change",
            "## Proving test",
            "## Path class",
        ):
            assert sec in i["body"]
        assert any("gh issue list --state all" in q for q in i["dedupe_search"])


def test_issue_title_is_at_most_70_characters():
    assert len(rf.issue_title("x" * 200)) == 70
    assert rf.issue_title("  short   title ") == "short title"


# ------------------------------------------------------------------ the report and the commands


def full_state():
    pre = pf_state()
    dd = dd_of(("arxiv:2405.00009", "new"))
    return {
        "preflight": pre,
        "fingerprint": {
            "predictors": ["p (baseline)"],
            "cards": {
                "c": {
                    "arch": "sm_90",
                    "fields": 1,
                    "null_values": 0,
                    "verified": 0,
                    "measured": 0,
                }
            },
            "suite_v0_workloads": {"gemm": 1},
            "pinned_upstreams": 1,
            "gaps": "absent",
        },
        "research": {
            "lanes": [
                {
                    "lane": "WebSearch",
                    "query": "q | with pipe",
                    "results": 3,
                    "status": "ok",
                }
            ],
            "lanes_not_run": ["Grok CLI"],
        },
        "dedupe": dd
        | {
            "counts": {"found": 2, "opened": 2, "exact_dup": 1, "idea_dup": 0, "new": 1}
        },
        "pairs": [
            {
                "a": "x:1",
                "b": "x:2",
                "signal": "ratio 60",
                "verdict": "same",
                "why": "repost",
            }
        ],
        "plan": rf.plan(
            dd, {"arxiv:2405.00009": sc(cls="docs", proposal={"change": "c"})}, 3
        )
        | {"candidates_lines": [{"id": "z", "rank": 1}]},
    }


def pf_state():
    return rf.preflight(
        Path("/nonexistent-root"),
        today=TODAY,
        run=fake_runner(),
        skip_gate=True,
        gate_note="n",
    )


def test_report_lists_candidates_verdicts_issue_and_what_was_not_done():
    text = rf.render_report(full_state(), dry_run=True)
    assert text.startswith("# chipcast-reinforce run 2026-11-20-c80ed21 (DRY RUN")
    for want in (
        "would open 1 issue(s)",
        "found 2 / opened 2 / exact-dup 1 / idea-dup 0 / new 1",
        "| T arxiv:2405.00009 |",
        "q \\| with pipe",
        "Lanes not run: Grok CLI",
        "### T arxiv:2405.00009",
        "same_idea_pairs",
        "No issue, branch or PR",
        "(not written in a dry run)",
    ):
        assert want in text, want
    assert rf.render_report(full_state(), True) == text  # deterministic


def test_a_dry_run_writes_the_report_and_json_only(tmp_path):
    root = root_with(tmp_path, src_row(1, "s"))
    md, js = rf.write_report(root, full_state(), dry_run=True)
    assert md == root / "research/runs/2026-11-20-c80ed21.md" and js.suffix == ".json"
    assert not (root / "research" / "candidates.jsonl").exists()
    assert (root / "research" / "sources.jsonl").read_text() == src_row(1, "s") + "\n"
    assert json.loads(js.read_text())["plan"]["issues"][0]["id"] == "arxiv:2405.00009"


def test_a_real_run_also_appends_candidates_lines(tmp_path):
    root = root_with(tmp_path, src_row(1, "s"))
    rf.write_report(root, full_state(), dry_run=False)
    line = json.loads((root / "research" / "candidates.jsonl").read_text())
    assert line["id"] == "z" and line["source_run"] == "2026-11-20-c80ed21"


def test_labels_dry_run_creates_nothing_and_a_real_run_creates_the_missing_ones():
    run = fake_runner()
    missing = rf.ensure_labels(run, dry_run=True)
    assert (
        "reinforce" not in missing
        and "needs-owner" in missing
        and "kind:card" in missing
    )
    assert not [c for c in run.calls if c[:3] == ["gh", "label", "create"]]
    run2 = fake_runner()
    rf.ensure_labels(run2, dry_run=False)
    created = [c[3] for c in run2.calls if c[:3] == ["gh", "label", "create"]]
    assert sorted(created) == sorted(missing)


def test_cli_stage_commands_need_preflight_first(tmp_path, capsys):
    rc = rf.main(["fingerprint", "--root", str(tmp_path), "--state", "s.json"])
    assert rc == 2 and "preflight" in capsys.readouterr().err


def test_cli_pipeline_end_to_end_on_a_throwaway_root(tmp_path, capsys):
    root = root_with(tmp_path, src_row(1, "alpha beta gamma"))
    state = tmp_path / "state.json"
    rf.save_state(state, {"preflight": pf_state(), "dry_run": True})
    cands = tmp_path / "c.json"
    cands.write_text(
        json.dumps(
            {
                "lanes": [
                    {"lane": "WebSearch", "query": "q", "results": 2, "status": "ok"}
                ],
                "lanes_not_run": [],
                "candidates": [
                    cand("https://arxiv.org/abs/2405.00001"),
                    cand("https://example.org/z"),
                ],
            }
        )
    )
    key = rf.dedupe.key("https://example.org/z")
    scores = tmp_path / "s.json"
    scores.write_text(json.dumps({key: sc(proposal={"change": "c"})}))
    base = ["--root", str(root), "--state", str(state)]
    assert rf.main(["dedupe", *base, "--candidates", str(cands)]) == 0
    assert rf.main(["plan", *base, "--scores", str(scores)]) == 0
    assert rf.main(["report", *base, "--dry-run"]) == 0
    md = (root / "research/runs/2026-11-20-c80ed21.md").read_text()
    assert "exact-dup" in md and "would open 1 issue(s)" in md


def test_the_script_has_no_command_that_opens_merges_pushes_or_approves():
    text = SCRIPT.read_text(encoding="utf-8")
    code = text.split('"""', 2)[2]  # skip the docstring
    for bad in (
        '"merge"',
        '"review"',
        "/approve",
        '"push"',
        '"branch"',
        '"checkout"',
        '"reset"',
        '"issue", "create"',
        '"pr", "create"',
        "curl",
        "urlopen",
        "requests",
    ):
        assert bad not in code, bad
    assert '"label", "create"' in code  # the one gh write, never reached by --dry-run


def test_a_candidate_that_names_a_listed_repo_goes_to_the_judge(tmp_path):
    # the paper shares few words with the repo's summary but names the repo (the PipeWeave case)
    row = SourceRow(
        id="gh:zksainx/pipeweave",
        score=80,
        summary="cross-hardware latency predictor with analytical features and small MLPs",
        year=2025,
        label="repository",
        language="English",
        link="https://github.com/zksainx/pipeweave",
        status="seed",
        added_date="2026-11-17",
        source_run="seed-2026-11-17",
    ).to_line()
    root = root_with(tmp_path, row)
    c = cand(
        "https://arxiv.org/abs/2601.14910",
        title="PipeWeave: Synergizing Analytical and Learning Models",
        summary="instruction pipelines feed a machine-learning model across 11 GPU types",
    )
    r = rf.dedupe_candidates(root, [c])["candidates"][0]
    assert r["verdict"] == "needs-judge" and r["name_hits"] == ["gh:zksainx/pipeweave"]
    assert (
        r["neighbors"][0][0] == "gh:zksainx/pipeweave"
        and "names an existing repo" in r["flags"][0]
    )
    j = {
        "candidates": {
            r["id"]: {
                "verdict": "same",
                "matched": "gh:zksainx/pipeweave",
                "why": "paper of the repo",
            }
        }
    }
    r2 = rf.dedupe_candidates(root, [c], j)["candidates"][0]
    assert r2["verdict"] == "idea-dup" and r2["matched"] == "gh:zksainx/pipeweave"
    assert rf.name_hits("nothing here", rf.load_sources(root)) == []
