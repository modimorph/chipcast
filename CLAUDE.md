# chipcast: rules for every agent session in this repo

Plan: `SIM-PLATFORM-PLAN-V3.md` and `SIM-PLATFORM-PLAN-V2.md` (outside this repo, in `chip-sim-research/`). Decisions: `DECISIONS.md`.

## Commit identity (the owner, 17 Nov 2026)
- The only author and committer is `modimorph <101812544+modimorph@users.noreply.github.com>`, set with `git config` inside this repo, never globally.
- Never add Claude/Anthropic attribution to a commit, PR title, PR body or issue. These forms are attribution: a `Co-Authored-By:` trailer naming Claude or Anthropic, any `@anthropic.com` address, "Generated with Claude" / "Generated with [Claude Code", a `claude.ai/` or `claude.com/` link. The words "Claude" and "Anthropic" and paths such as `.claude/hooks/guard.py` are fine in text. `gates/check_attribution.py` checks exactly these forms.
- Never use a bot or second identity.
- After each commit run `git log -1 --format='%an <%ae>%n%B'`. It must show only modimorph and no Claude line.
- The `.git/hooks/commit-msg` hook strips the same forms. Re-install it in a fresh clone: `cp scripts/commit-msg.sh .git/hooks/commit-msg`.

## Build phase (the owner, 17 Nov 2026)
- Until the tag `v0.1.0` exists on origin, commit and push straight to `main`. No issues, no PRs, no approval step.
- The hook checks `git ls-remote --tags origin v0.1.0`. When the tag exists, or origin cannot be reached, push to `main` is blocked again and the issue, PR, `/approve` flow applies.
- Every other block stays: no PR review, no protected approval comment, force pushes are always blocked.

## Never
- Never write a token, key or password to any file in the repo. Secrets live in env vars, the keyring, `~/.modal.toml` or Actions secrets.
- Never run `gh pr review`, or `gh api` with `/reviews`. Never post the protected approval comment (`/approve` plus `-protected`); only the owner does.
- Agents may post `/approve <40-hex head sha>` and merge a PR (`gh pr merge`) once tests and `make gate` pass and CI is green (the owner, 5 Dec 2026: internal home app; first set 22 Nov 2026).
- Never write `config/spend_ok.txt`, `config/budget.yaml` or `config/chips.yaml`.
- Never push to `main` once the tag `v0.1.0` exists on origin. Never force-push.
- Never edit `ledger/` by hand (the CLI writes it on the `ledger` branch).
- Never edit an existing file in `tests/`, and never weaken a gate, to make a check pass. Add new tests instead.
- No `torch` and no model run on the Mac. No big downloads on the Mac. No full upstream clones.

## Always
- Run `make gate` before any commit.
- Stop rule: if a step's check fails, make one fix attempt from the exact error. If it still fails, stop and report.
- Add a dependency only at the newest release that is at least 14 days old. Record version and date in `DECISIONS.md`.

A PreToolUse hook (`.claude/hooks/guard.py`) blocks the commands above for agent sessions started in this repo.
