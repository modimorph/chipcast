# DECISIONS (chipcast v0.1)

## S0: preconditions, logged 17 Nov 2026 (`date`: Tue Nov 17 18:19:40 UTC 2026)
The owner's answers, 17 Nov 2026:
- (a) Create private repo `modimorph/chipcast`: yes.
- (b) Up to $5 Modal spend for v0.1: yes.
- (c) Move `FINAL-SOURCES.md` in as `research/sources.jsonl`: yes.
- (d) Flow = issue, PR, the owner's approval, merge, version. No auto-merge.
- (e) No bot. Every commit and PR is authored by `modimorph`.
- (f) Send manifest hashes to sigstore TSA and OpenTimestamps: yes, both.
- (g) `uv tool install opentimestamps-client==0.8.0` on the Mac: yes.

Lead decisions, 17 Nov 2026:
- Consequence of (e): GitHub cannot count a self-approval, so "1 approving review + include administrators" would block every merge. Branch protection on `main` (if the plan allows it): required approving reviews = 0; required status checks `gate`, `acceptance`, `approval`; no force-push; no deletion; enforce admins. `ledger`: no force-push, no deletion.
- Approval = a PR comment by `modimorph` whose body is exactly `/approve <head sha>`. `gates/check_approval.py` passes only if such a comment exists for the current head SHA. A workflow on `issue_comment` and `pull_request` runs it and posts a commit status with context `approval` on the PR head SHA via `gh api repos/:owner/:repo/statuses/<sha>`.
- The repo PreToolUse hook also blocks agents from posting `/approve`. Residual risk R15 stays.
- Where build commits land: `main` gets only the S1 scaffold (initial push, before protection). S2-S14 commit to `build/v0.1`. S11 opens draft PR `build/v0.1 -> main`. `gate.yml` and `acceptance.yml` run on `pull_request` for any base. S13's card update and S14 go on their own branches cut from `build/v0.1`, with PRs based on `build/v0.1`.
- Extra guard: `gate` also runs `gates/check_attribution.py`: fails if any commit in the PR range has an author or committer other than modimorph, or a Claude/Anthropic trailer.

## S1: build-day decisions (17 Nov 2026)
Dependency pins (rule: newest release at least 14 days old on 17 Nov 2026; PyPI upload dates):
| Package | Pinned | Upload date | Note |
|---|---|---|---|
| pydantic | 2.14.2 | 2026-10-29 | 2.14.3 (2026-11-05) is only 12 days old |
| pyyaml | 6.0.3 | 2025-09-25 | latest |
| rapidfuzz | 3.14.6 | 2026-08-30 | latest |
| rfc3161-client | 1.0.9 | 2026-09-14 | latest |
| pytest (dev) | 9.2.0 | 2026-10-27 | latest, 21 days |
| ruff (dev) | 0.17.3 | 2026-10-27 | 0.17.4 (11-05) and 0.17.5 (11-12) are under 14 days |
| pre-commit (dev) | 4.7.0 | 2026-10-12 | latest |
| opentimestamps-client (uv tool) | 0.8.0 | 2026-10-27 | approved by the owner (g) |
| gitleaks (binary) | v8.30.1 | 2026-03-21 | SHA256 checked against the release checksums file; installed to `~/.local/bin` |

- `.pre-commit-config.yaml` uses local hooks (gitleaks binary on PATH, `uv run ruff`) instead of the `gitleaks/gitleaks` pre-commit repo. That repo builds with Go and pre-commit would download a Go toolchain (about 70 MB) over the hotspot. CI (S11) may use the pinned repo hook. A fail-hook also refuses secret-looking file names (`.env`, `*.pem`, `*.key`, `*.p12`, `.modal.toml`, `credentials*`).
- `.gitignore` has `*secret*` per v3 §4.2, with explicit un-ignore lines for `gates/check_no_secrets.py` and `tests/test_no_secrets.py`.
- `uv init` filled the package author from the local git configuration. It was set to the modimorph noreply identity.
- `commit-msg` hook text (from `.claude/rules/git-commits.md` in the controller folder; install in `.git/hooks/commit-msg`, chmod +x):
  ```sh
  #!/bin/sh
  grep -viE '^(Co-Authored-By:.*(Claude|anthropic)|.*Generated with \[?Claude Code)' "$1" > "$1.tmp"; mv "$1.tmp" "$1"
  ```

## S1: repo, branches, branch-protection probe (17 Nov 2026, 18:2x UTC)
- `gh api user --jq .login` printed `modimorph`. Repo `modimorph/chipcast` created private. `main` holds only commit 8b26803 (S1 scaffold). Default branch set to `main`. Orphan `ledger` branch (commit 77d0281, `ledger/.keep`) pushed. All other commits go on `build/v0.1`.
- Mistake, fixed: a hook test left the local branch named `scratch-test`, so `gh repo create --push` first pushed it as the remote default branch. Local branch was renamed to `main`, `main` was pushed, the default branch was set to `main`, and the remote `scratch-test` branch was deleted. The commit sha is unchanged.
- `ots --version` printed `v0.8.0` (`uv tool install opentimestamps-client==0.8.0`, approved in (g)).
- Branch-protection probe on `main` (PUT /repos/modimorph/chipcast/branches/main/protection; body: required checks `gate`, `acceptance`, `approval`; 0 required approving reviews; enforce admins; no force-push; no deletion). Raw answer:
  - `HTTP/2.0 403 Forbidden`
  - `{"message":"Upgrade to GitHub Pro or make this repository public to enable this feature.","documentation_url":"https://docs.github.com/rest/branches/branch-protection#update-branch-protection","status":"403"}`
- Same PUT for `ledger` (no required checks, enforce admins, no force-push, no deletion): the same `403 Forbidden` and the same message. `GET /repos/modimorph/chipcast/rulesets`: the same `403`.
- Meaning: platform protection is unavailable on this plan while the repo is private. `check_approval.py`, the PreToolUse hook and (once S10 builds it) the `gate` attribution guard are the only enforcement until the repo is public or the plan is upgraded (risk R15). The lead and the owner decide whether to upgrade. The probe body is kept to re-run later: required checks `gate`, `acceptance`, `approval`, `required_approving_review_count` 0, `enforce_admins` true.
- Checks run on 17 Nov 2026: `uv run python -c "import chipcast"` exit 0; gitleaks 0 leaks; a fake `.env` committed with `git add -f` was refused by the pre-commit hook `forbid-secret-files` and by gitleaks (both rules `modal-token-id` and `modal-token-secret` fired); a fake token in `notes.txt` was refused by gitleaks.

## S2: upstream reading (17 Nov 2026)
- Files fetched by pinned ref with `gh api .../contents/<path>?ref=<ref>`; no clone. Notes: `docs/upstream-reading.md`.
- plan40 has no remote ref. The pin is the file sha256 (in the notes).
- `net_guard.ps1` was added to the plan40 list because `gpu_run.sh` and `net_guard.sh` call it.
