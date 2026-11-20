---
name: chipcast-reinforce
description: Research new sources and methods for chipcast, drop what research/sources.jsonl already holds, rank what is left and plan changes. Steps 0-3 are scripted; use `--dry-run` to get a report with no issue, branch or PR. The owner runs it on demand.
---

# /chipcast-reinforce

Source of truth: `SIM-PLATFORM-PLAN-V3.md` section 6 (outside this repo, in `chip-sim-research/`).
Own wording. No text is copied from any other project; `karpathy/autoresearch` and the other
loops in `UPSTREAMS.md` are idea-only (a copy would need an "Adapted from" header and a row).

Invocation: `/chipcast-reinforce [--since YYYY-MM-DD] [--focus kernel|serving|cards|method] [--max-adopt 3] [--dry-run]`

## Limits (every run)
- Never spends GPU money. Never downloads over 100 MB. Never touches anything outside this repo.
- Never approves or merges. Never posts `/approve`. The repo hook blocks those calls.
- No bot, no second identity: every commit and PR is authored by `modimorph`. No Claude or Anthropic
  attribution anywhere.
- Review queue: 3 or more open `reinforce` PRs means `--max-adopt 0`; the run still does steps 0-3
  and sends every proposal to `research/candidates.jsonl`.
- Kill switch: `research/PAUSE_REINFORCE` on `main` stops the run after step 2.
- `--dry-run` runs steps 0-3 and nothing else: no issue, no branch, no PR, no label, no line in
  `research/sources.jsonl`, no line in `research/candidates.jsonl`. Its only output is the report.

## What is scripted
`scripts/reinforce.py` keeps one JSON state file (`runs/reinforce/state.json`, git-ignored).
`scripts/dedupe.py` holds the dedupe key (frozen rules, golden vectors) and the same-idea pair finder.

| Command | Step | What it does |
|---|---|---|
| `reinforce.py preflight --dry-run` | 0 | clean `main`, `git pull --ff-only`, `make gate`, base SHA, window start, open `reinforce` PR count, pause file |
| `reinforce.py fingerprint` | 0/1 | predictors, cards, suite, upstreams; prints the query list (layer x chip) |
| `reinforce.py pairs --judge J.json` | 2 | the `same_idea_pairs` of the live file, with the judge's verdicts |
| `reinforce.py dedupe --candidates C.json --judge J.json` | 2 | exact key, neighbors, judge verdict per candidate |
| `reinforce.py plan --scores S.json` | 3 | rank, proposals for the top `--max-adopt`, issue drafts |
| `reinforce.py report --dry-run` | 3 | writes `research/runs/<date>-<sha7>.md` and `.json` |
| `reinforce.py labels --dry-run` | 4 | lists the labels step 4 needs; without `--dry-run` it creates them |

## Steps
**0. Preflight.** `reinforce.py preflight` (add `--dry-run` for a dry run). It must say `ok`. If
`make gate` is red or the tree is dirty, stop: a broken baseline makes every later decision
meaningless. Then `reinforce.py fingerprint`.

**1. Research (at most 3 Sonnet subagents, read-only).** Run the queries from `fingerprint`, in the
languages English, Chinese, Japanese, Korean and Turkish. Lanes: Grok CLI in plan mode, WebSearch,
`gh api search/repositories?q=...+pushed:>SINCE`, arXiv listings, the CJK blog sites, and the
version and changelog check of each pinned upstream. Every candidate must be **opened**
(WebFetch or `gh api`) and carry an evidence grade `metadata`, `abstract` or `full_text`. A
candidate that cannot be opened is dropped (Grok invented URLs in round 1). A failed search is not
proof of absence: record each lane and query with its result count. Write
`{"lanes": [{lane, query, results, status}], "lanes_not_run": [...], "note": text,
"candidates": [{title, link, summary, year, label, language, opened, evidence_grade}]}`.

**2. Dedupe.**
1. `reinforce.py pairs` lists the candidate same-idea pairs of the current file; the judge decides
   each (below). Nothing is ever deleted from `sources.jsonl`.
2. `reinforce.py dedupe --candidates C.json` gives exact-key hits and the top 5 neighbors of every
   new candidate. A key hit means drop. A `withdrawn` row still counts as present.
3. **Same-idea judge (one Sonnet subagent).** Input: each candidate with its 5 neighbors, and the
   pairs. Question: is this the same artifact or the same idea republished (repost, translation,
   blog about a paper, mirror, X summary, new arXiv version, renamed repo)? Output
   `{"candidates": {<key>: {verdict: same|different|unsure, matched: <id>, why}},
   "pairs": {"<idA>|<idB>": {verdict, why}}}`. `same` drops the candidate and records the match.
   `unsure` keeps it with the flag `possible_dup` at half rank.
4. A rejected item (`research/rejected.jsonl`) comes back only with new evidence: a new version, a
   code release or a measured result.

**3. Rank and plan (one Opus subagent).** Score every survivor 0-100 (usefulness to this
platform; no language or fame bias). Add `fit_now` (0, 0.5 or 1: does it map to an existing
extension point and can `make gate` check it), `effort` S, M or L, and a `path_class`
(`research-only`, `card`, `predictor`, `suite`, `adapter`, `scoring`, `runner`, `docs`). Output
`{<key>: {score, fit_now, effort, path_class, title, proposal: {problem, target_files, change,
proving_test, expected_replay_effect}, needs: [gpu|download_over_100mb|license|protected_path],
card_sources: [urls], makes_rough_prior_default: bool}}`. Then `reinforce.py plan --scores S.json`.
Rules: rank = score x fit_now / effort_weight (S 1, M 2, L 4); a card value needs two independent
primary sources or it stays `null` or `verified: false`; a proposal that makes a `rough_prior`
predictor a default is dropped; new predictors enter as `candidate`.

Then `reinforce.py report --dry-run` (or without the flag for a real run). Commit the report under
`research/runs/`. A dry run ends here.

## Steps 4-9 (not scripted yet; only `--dry-run` has run)
A real run continues as v3 section 6.3 says. Do not start these from a dry run.
4. **Issue** (automatic): dedupe search with `gh issue list --state all --search`, by terms, by touched
   path and by source `id`; comment on a match, otherwise `gh issue create` with the five sections,
   one `kind:*` label and `reinforce`. Anything that needs GPU, a big download, a non-allowlisted
   license or a protected path stops here with the label `needs-owner`. Run `reinforce.py labels`
   once first.
5. **Branch and draft PR**: one branch `reinforce/<issue>-<slug>` per proposal, a Sonnet implementer,
   `make gate`, one retry, else reset and `rejected.jsonl`. Appending `adopted` lines to
   `research/sources.jsonl` waits for the owner's answer on decision C3.
6. **CI acceptance criteria** come from `gates/acceptance.py`, never from the author.
7. **Fresh-session audit** by a session that is not the implementer.
8. **The owner approves** (required, no exception) and merges.
9. **Version**: `scripts/version.py` (not built yet) will compute the bump; `release.yml` tags.
