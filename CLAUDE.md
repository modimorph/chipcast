# chipcast: rules for every agent session in this repo

Plan: `SIM-PLATFORM-PLAN-V3.md` and `SIM-PLATFORM-PLAN-V2.md` (outside this repo, in `chip-sim-research/`). Decisions: `DECISIONS.md`.

## Commit identity (the owner, 17 Nov 2026)
- The only author and committer is `modimorph <101812544+modimorph@users.noreply.github.com>`, set with `git config` inside this repo, never globally.
- Never add `Co-Authored-By:`, "Generated with Claude Code", a session link or any Claude/Anthropic text to a commit, PR title, PR body or issue.
- Never use a bot or second identity.
- After each commit run `git log -1 --format='%an <%ae>%n%B'`. It must show only modimorph and no Claude line.
- The `.git/hooks/commit-msg` hook strips Claude trailers. Re-install it in a fresh clone (`.claude/rules` text is in `DECISIONS.md`).

## Never
- Never write a token, key or password to any file in the repo. Secrets live in env vars, the keyring, `~/.modal.toml` or Actions secrets.
- Never run `gh pr review`, `gh pr merge`, or `gh api` with `/reviews` or `/merge`.
- Never post a `/approve` comment. Only the owner approves.
- Never push to `main`. Work on `build/v0.1` or a branch cut from it.
- Never edit `ledger/` by hand (the CLI writes it on the `ledger` branch).
- Never edit an existing file in `tests/`, and never weaken a gate, to make a check pass. Add new tests instead.
- No `torch` and no model run on the Mac. No big downloads on the Mac. No full upstream clones.

## Always
- Run `make gate` before any commit.
- Stop rule: if a step's check fails, make one fix attempt from the exact error. If it still fails, stop and report.
- Add a dependency only at the newest release that is at least 14 days old. Record version and date in `DECISIONS.md`.

A PreToolUse hook (`.claude/hooks/guard.py`) blocks the commands above for agent sessions started in this repo.
