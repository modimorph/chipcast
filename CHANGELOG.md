# Changelog

Newest first. After `v0.1.0` every entry comes from a pull request that the owner approves.

## v0.1.0 (2026-11-20)

First tagged version. It ends the build phase: from this tag on, a change to `main` needs an issue, a pull request, the owner's `/approve <head sha>` comment, a merge and a version.

The heading reads `v0.1.0`, not `0.1.0`, on purpose. `release.yml` creates a tag by itself when a push to `main` adds a heading `## <version>` while the tag is absent. Here the tag is made by hand as the last step, after every check. The heading cannot be changed after the tag (`main` is closed), so it stays.

### Added
- Library and command `chipcast` (13 commands): `card` (`lint`, `update`), `predict`, `freeze`, `store-run`, `settle`, `ots-upgrade`, `ots-stamp`, `sync-workflow`, `report`, `score`, `spend`, `verify`, `readme-table`.
- Predictors: `spec_roofline` (datasheet baseline), `wave_scaling` (adapted from Habitat, Apache-2.0), `eff_transfer` (rough prior, abstains outside a four-check slice).
- Suite v0: 56 workloads. Five hardware cards (RTX 4090, H100 SXM, H200, B200, B300), every number with a source and a date; a measured value sits next to the spec value, never over it.
- Integrity chain: RFC 3161 token from the sigstore timestamp authority and an OpenTimestamps proof on every freeze manifest; an append-only `ledger` branch with hash chains; `settle` checks hashes, stamps, order in time and held-out status; `check_ledger` re-runs the settle checks from stored files.
- Bench kit (same code on every chip) and runners: `runners/pc4090.sh` (own RTX 4090) and `runners/modal_app.py` (rented chips, with a launch gate and a spend gate: $5 cap for v0.1).
- Scoring: MdAPE with a cluster-bootstrap 95% interval, P90, signed bias, coverage, rank accuracy; a cell with n under 30 or under 5 workload families prints `INSUFFICIENT`.
- Eight gates in `make gate` and CI workflows `gate`, `acceptance`, `approval`, `ledger`, `release`; the guard hook for agent sessions; a commit-attribution check.
- Research intake: `research/sources.jsonl` (150 scored sources) and the `/chipcast-reinforce` dry run (steps 0-3; report `research/runs/2026-11-20-cbdabc8.md`).

### Results
All numbers come from the ledger reports. The intervals are over workloads on one chip, not over chips. Nothing here is a headline: go-bar item 1 fails (see Known limits).

| Chip, tier | Predictor | Cell | n | MdAPE [95% interval] | Report |
|---|---|---|---|---|---|
| RTX 4090, T0 (calibration data) | spec_roofline | all, same instruction class | 44 | 11.5% [9.0%, 16.3%] | `v0.3-rtx4090` |
| RTX 4090, T0 (calibration data) | spec_roofline | gemm, same instruction class | 41 | 13.5% [10.6%, 16.5%] | `v0.3-rtx4090` |
| H100 SXM, T1 | wave_scaling | gemm, instruction class differs | 41 | 29.1% [16.5%, 44.6%] | `v0.1-h100` |
| H100 SXM, T1 | spec_roofline | all, same instruction class | 44 | 31.6% [22.6%, 51.9%] | `v0.1-h100` |
| H100 SXM, T1 | spec_roofline | gemm, same instruction class | 41 | 34.3% [25.7%, 55.2%] | `v0.1-h100` |

Both H100 predictors under-predict the time (signed bias -29% to -34%) and miss the 20% bar. Coverage of the 80% interval: 34% (`wave_scaling`) and 17% to 23% (`spec_roofline`). Rank accuracy passes (95% to 97%, with a Wilson interval over pairs that is optimistic). Every other cell reads `INSUFFICIENT`. Spend: $0.06 of the $5.00 v0.1 cap.

### Known limits
- **Go-bar item 1 prints FAIL for the H100.** Run `h100-20261120a` (110 rows) settled with `order_witness: self`. A launch bug caused it (fixed in `4d253df`). The ledger is append-only, so those rows stay next to the scored run `h100-20261120b` (provider-witnessed, 110 rows `ok`). The rule counts every self-witnessed target record, and it was not bent.
- **The RTX 4090 results are `order_witness: self`, tier T0.** They are calibration data. They never count as an accuracy claim.
- **Thin cells read `INSUFFICIENT`.** Copy, attention decode, GEMV and every cell with unknown instruction class have n under 30 or too few families.
- **OpenTimestamps proofs read "attested (not verified against a block)" offline.** `ots verify` needs a Bitcoin node or the network and was not run. The H100 manifest and the second RTX 4090 manifest are still `pending` (calendar attestation only, no Bitcoin block yet); `chipcast ots-upgrade` stores the block proof once it exists.
- **No branch protection.** GitHub does not offer it on a private repository on the free plan (HTTP 403). The guard hook and the gates are the only enforcement. A session started outside the `chipcast/` folder does not load the hook.
- **`eff_transfer` abstained on all 56 H100 workloads.** It has no in-slice record and appears in no tier table.
- The fp8 value measured on the RTX 4090 (334.2 TFLOPS) is a single loaded-clock sample (about 2% read noise). One fp8 shape reads 101.6% of its loaded-clock peak; the card says so.

### Open lines carried to v0.1.1
Changes go through a pull request and the owner's `/approve`. The issues stay open.
- #2: the +24 h sample of the Modal `created_at` retention (R16); the run `h100-20261120a` rows that keep go-bar item 1 at FAIL.
- #7: the loaded-clock line (one fp8 shape above its own loaded-clock peak); the `v0_1_until` date and the spend estimate.
- #17: an empty Modal app with the right name passes the order check (needs the owner); the legacy OpenTimestamps file shape (two existing test files and a third that pins it must change together).
- #33: `approval.yml` still lists a skipped run for every plain issue comment; the loaded-clock sampler (P2-4).
- #13: the guard hook for sessions opened in the parent folder.
- #16 holds four decisions for the owner (C3 sources, going public, B300, contributors). Feature work #41 to #43 starts after this tag.

## 0.2.0 (2026-11-20)

Owner decisions after `v0.1.0`, in one pull request (issues #16, #17, #7, #33 and #2). The branch is called `v0.1.1-owner-decisions`; the version is `0.2.0` because the bump is computed from the diff (library code and the schema change), not chosen. `release.yml` tags `v0.2.0` when this is merged. This section sits at the end of the file because `CHANGELOG.md` is append-only.

### Added
- `arch_source` on every hardware card: the source of `arch` (NVIDIA's CUDA GPUs page, compute capability). The B300 card says `sm_103` with its source. `chipcast card lint` (the command) refuses a card without a sourced `arch`. (#16)
- One fixed sentence about the Modal order residual, printed in every report and in the README. (#17)

### Changed
- The library call refuses the legacy OpenTimestamps file shape too (before: only the command line did). `allow_unstructured` is kept and does nothing. (#17)
- `.claude/hooks/guard.py` reads `git push` through git's global options (`-C`, `-c`, `--git-dir`, `--no-pager`) and applies the same strip to the spend-config write check. (#17)
- Decisions recorded, no code: going public and contributors stay as they are (private, one author) until the go/no-go around 16 Feb 2027; the skipped `approval` runs are accepted (#33); v0.1.0 ships with go-bar item 1 at FAIL and no "superseded run" rule (#2).

### Fixed
- Three existing test files built or pinned the legacy OpenTimestamps shape; they now build real-shaped proofs and expect the refusal (listed in the pull request body, with the owner's approval).

### Sources
- None in this pull request. The `adopted` line for `gh:geoffxy/habitat` (score 90, chosen by the author of the pull request) is part of the owner edit below.

### Scores
- No score changes. No ledger write, no run, no spend.

### Open after this version
- The owner edit in the pull request body (two parts, the owner only): #7 `v0_1_until` set to `2026-11-20` in the budget config file (the guard hook blocks agents), and the #16 C3 `adopted` line for Habitat (three existing tests pin the sources file). Until it is pushed, `v0_1_until` stays `null` and the sources file stays at 150 lines. The same patch edits the existing tests that pin both values.
- #2: the +24 h sample of R16 (about 13:10Z on 21 Nov 2026); go-bar item 1 stays at FAIL.
- #7 and #33: the loaded-clock line and sampler (need the 4090); #13: the guard hook for sessions opened in the parent folder.

## 0.2.1 (2026-11-22)

Owner exception for protected paths and the diff budget (pull request #45). PATCH: gates, CI files, the guard hook and docs only; the bump is computed from the diff. `release.yml` tags `v0.2.1` when this is merged. Appended at the end because `CHANGELOG.md` is append-only.

### Added
- `gates/check_exception.py`: a PR comment `/approve-protected <40 hex head sha>` by `modimorph` waives only the `check_protected` findings and the `check_diff_budget` line count at that sha, and only when the PR body's `protected-exception` block names exactly those paths and that count. The checking code comes from the default branch, never the PR head.
- `owner-exception` commit status, posted by `approval.yml`, which re-runs the latest `gate` run of the head sha when the grant appears, is edited or is deleted.

### Changed
- `gates/run_gates.py` accepts `--owner-waived` (skips only `check_protected` and `check_diff_budget` and prints why); `gate.yml` passes it only after the default branch's `check_exception.py` exits 0.
- `.claude/hooks/guard.py` also blocks posting `/approve-protected`, and treats `gh api graphql` and `curl` to the GitHub API as comment channels.

### Never waived
- Every other gate, the new-dependency budget, `gates/`, `.github/`, `Makefile`, `.gitleaks.toml`, `research/sources.jsonl`, and deleting or renaming an existing test. See `DECISIONS.md`.

## 0.3.0 (2026-11-23)

Suite v1 generator, issue #48 part 1 (PR-A). MINOR: a new suite workload table and a bench change. No suite file is written yet: `suites/v1c.yaml`, `v1x.yaml` and `v1y.yaml` follow in PR-B1 and PR-B2. No ledger write, no run, no spend, no v1 id measured or predicted. Appended at the end because `CHANGELOG.md` is append-only.

### Added
- `src/chipcast/workloads.py`: `v1_suites()` builds `v1c` (7 calibration rows), `v1x` (219 dev rows, 4090 first) and `v1y` (204 test rows, H100 only) from 17 (N, K) pairs of Llama-3.1-8B, Mistral-7B-v0.3, Qwen3-14B, Qwen3-32B and Llama-3.3-70B. Seeds 20261122 (split) and 20261123 (run order). No (N, K) pair is in both `v1x` and `v1y`; no id, shape or (N, K) pair is in suite v0. `render_v1()` writes one line per workload.
- `tests/test_suite_v1.py`: row counts 7/219/204, 17 pairs, zero overlap with v0, determinism, hand-computed `analytic()` values, pinned sha256 of each id list.

### Changed
- `bench/run_suite.py`: the smoke gate takes its copy and GEMM ids per suite (`smoke_ids`). Suite v0 keeps `copy.1GiB` and `gemm_bf16.8192x8192x8192`. Any other suite uses its own largest copy and largest bf16 GEMM row.

### Sources
- None. Model configs read from each model's public `config.json` on 22 Nov 2026 (see the plan for issue #48).

### Scores
- No settled-score change.

### Open after this version
- PR-B1 (`v1c`, `v1x` files and hash pins) and PR-B2 (`v1y` file and hash pin). Each needs the owner's approval and merge.

## 0.4.0 (2026-11-23)

Suite v1 files, issue #48 part 2 (PR-B1). MINOR: two suite files and a bench change, new tests and one bench fix. No ledger write, no run, no spend, no v1 id measured or predicted. Appended at the end because `CHANGELOG.md` is append-only.

### Added
- `suites/v1c.yaml` (7 rows) and `suites/v1x.yaml` (219 rows), written by `chipcast.workloads.render_v1`. `suites/v1y.yaml` follows in PR-B2.
- `tests/test_suite_v1_files.py`: sha256 pin of each file, file equals a fresh render, run order pinned for all three blocks, the unaligned-N rule (a multiple of 8, not of 64, with an aligned twin), v0 smoke ids for any `--only` subset.

### Fixed
- `bench/run_suite.py`: `smoke_ids` returns the fixed v0 pair whenever no id starts with `v1.`. In 0.3.0 an `--only` subset of v0 without `copy.1GiB` or `gemm_bf16.8192x8192x8192` checked the largest row of the subset. It checks nothing again, as before 0.3.0.

### Sources
- None.

### Scores
- No settled-score change.

### Open after this version
- PR-B2 (`v1y` file and hash pin).

## 0.5.0 (2026-11-23)

Suite v1 held-out file, issue #48 part 3 (PR-B2). MINOR: one suite file and a runner change. No ledger write, no run, no spend. No v1y id is measured, predicted or run; the file only lists the ids.

### Added
- `suites/v1y.yaml` (204 rows), written by `chipcast.workloads.render_v1`. It completes the three v1 files.
- `tests/test_suite_v1y.py`: sha256 pin of the file, file equals a fresh render, families pinned per block (v1c 3, v1x 39, v1y 33) and per regime of v1x and v1y, smoke ids keyed on the suite field.

### Changed
- `bench/run_suite.py`: `smoke_ids` returns the fixed v0 pair only when every row is suite v0 (a row without `suite` counts as v0, an empty list too). Any other suite uses its own largest copy and bf16 GEMM, so a future `v2.` suite gets a smoke check. v0 runs and `--only` subsets of v0 behave as in 0.4.0.

### Sources
- None.

### Scores
- No settled-score change.

### Open after this version
- Freeze order for v1y (freeze B), `suite` field in the score record, per-arch expected kernel, kinds beyond GEMM, copy and attention decode.

## 0.6.0 (2026-11-23)

New predictor `roofline_floor`, sum form, issue #46 (PR-2). MINOR: a new predictor and an additive card field. No ledger write, no run, no spend, no freeze. This version number is the next one the acceptance check accepts from `main` at 0.5.0. Open PR #56 also claims 0.6.0 and merges first, so a rebase and a re-bump to 0.7.0 follow after it.

### Added
- `chipcast.predictors.roofline_floor` (tier `candidate`): `t = t_launch + max(FLOPs / P_ach, bytes / BW_ach)` from the target card only. It abstains, naming the key, when `peak_tflops.<dtype>.measured`, `mem_bandwidth_gb_s.measured` or `launch_empty_us` is missing, and on a workload with no FLOPs and no bytes. Registered in `loop.PREDICTORS` and `schema.ALLOWED_PREDICTORS`; like `spec_roofline` it needs no source run. It reads target-card measurements, so it is not zero_shot: `RooflineFloor.zero_shot_ok = False` and `build_records` abstains on every workload (check `mode`) until the card update PR adds a calibrated freeze path. No zero_shot record can carry its numbers.
- Optional card field `launch_empty_us` (a measured value in microseconds, outside `iter_fields()`). No card file sets it yet. `tests/test_issue46_launch_provenance.py` checks a filled value: ledger run, `launch.*` workload, source prefix, value = ledger ms x 1e3.
- `tests/test_issue46_roofline_floor.py` and `tests/fixtures/h100_20261120b_ms.json` (the 56 `value` numbers of ledger run `h100-20261120b`, copied read-only).

### Sources
- None.

### Scores
- No settled-score change. Reproduces the look-back on the fixture: H100 gemm and GEMV, n=46, MdAPE 4.86% against 4.9% (exact 4.8627%; in-sample: constants from the run it scores; not a held-out result).
- Known limit, launch double count: each peak is F / t_measured, so one launch is inside it already; the sum counts it twice on the peak-setting rows (+0.9% on `gemm_fp8.8192^3` and `copy.1GiB`). Formula unchanged.

## 0.7.0 (2026-11-23)

Freeze-order guard, issue #48. MINOR: a library module and a bench change. No ledger write, no run, no spend. #57 merged first as 0.6.0; #56 is open.

### Added
- `src/chipcast/freeze_order.py`: a held-out row (a `v1y` id, or any id with a `v1y` shape or its m<->n transpose; truth from the generator, not from files) runs only if it is the generator's row for its id and the named freeze predicts that id, stamped before the start. `store-run` checks by id only (a line has no shape). Fails closed; never creates a ledger worktree. `bench/run_suite.py` (real runs, exit 5; a package-free copy of the keys in `bench/common.py`) and `store-run` call it. v0, v1c, v1x never open the ledger.
- Open: `Ledger.store_measurement`, a direct push to `ledger`, `check_ledger` (protected), `runner_gate.check_launch` and the Modal host check (runners PR) skip the guard; the freeze's predictors are not checked.

## 0.8.0 (2026-11-26)

Re-score a report from its pinned commits, issue #60. MINOR: a new command and three additive report fields. No settled-score change; no ledger write, run, spend or gate. On `v0.1-h100` and `v0.3-rtx4090` (unpinned) the re-score is EQUAL: it proves the table follows from the ledger bytes and the code, nothing more. #56 and #59 are open at 0.8.0, so a re-bump may be needed at merge.

### Added
- `scripts/rescore.py --report <name> [--ledger-ref origin/ledger]`: archives the pinned commit and the ledger before the report's first commit, scores again, compares every numeric field by path tuple. Exit 0 EQUAL (EQUAL UNPINNED for an old report: numbers only), 1 DIFFERENT, 2 cannot run, 3 OVERRIDDEN (`--chipcast-commit` differs from the pin). The last line names the sections not compared (`spend` and the pins).
- Report fields `chipcast_commit`, `scorer_sha256` and `ledger_inputs_sha256`, in the JSON and a Provenance section. Old reports still load; a pinned report missing a pin field is DIFFERENT. Tests in `tests/test_issue60_rescore.py`.

## 0.9.0 (2026-11-26)
Run-to-run noise floor, step 1, issue #62. MINOR: a library module, a report function and a read-only script (`scripts/noise_floor.py`, `git show` only). No ledger write, no run, no spend, no settled-score change. H100 pair `a` vs `b`: median gap 30.5%, P90 76.0%, n 56 in 21 families (this one pair; cause untested). 4090 pair: median 0.7%.
- `chipcast.noise_floor`: gap `|a-b| / mean(a,b)`, median, P90, families, unpaired and excluded counts. Input rows are validated: a bad row gives one stderr line with file and physical line number, exit 2, no traceback.

## 0.10.0 (2026-11-26)

Kernel sanity counts, issue #64. MINOR: a derived flag and a new report section; no score change, no ledger write, no run, no spend. A line is flagged for review when a stored kernel name holds an `sm<NN>` tag other than the card's arch. Lines with no such tag are not checked (70 of the 112 RTX 4090 lines in the four stored runs). `scripts/kernel_sanity_counts.py` prints the section over `origin/ledger`: exit 0 when a tag was compared, 1 when none was, 2 on an error. Tests in `tests/test_issue64_kernel_sanity.py`.

## 0.11.0 (2026-11-26)
Run-to-run noise floor, follow-up to 0.9.0, issue #62 (part of; step 2 stays deferred). MINOR because `src/chipcast/noise_floor.py` changes (library code). No ledger write, no run, no spend, no settled-score change; the printed table of both pairs is unchanged. Open PRs #56, #59 and #68 may force a re-bump at merge.

### Added
- `docs/NOISE-FLOOR.md`: the full write-up (counts from one H100 pair and one 4090 pair; no interval, cause untested, no threshold) and a `DECISIONS.md` entry.

### Fixed
- A workload id that cannot encode as UTF-8 (a lone surrogate) is refused with file and row; the table is built and printed inside the error handler.
- A JSON object with a duplicate key is refused with file and row.
- A Python int over 4300 digits keeps the row context in the error.
- A git error with a blank stderr gives one line, not `IndexError`.
- The gap subtracts before scaling (scaling stays as the overflow fallback), so it is within one ulp of exact near the 10% line.
- New tests in `tests/test_issue62_followup.py`, including a two-file success run through `main`.

## 0.12.0 (2026-11-26)

`chipcast try`, issue #65, part A of two (part of): a library only, no command and no log yet (part B). `chipcast.try_loop.compare` scores a candidate against a baseline on settled data: family medians, exact sign-flip test, INCOMPARABLE (no effect, no p) when the candidate abstains on a baseline-scored row. Criterion: under a true null, false IMPROVED at most 2.5%; tested with 300 seeded runs and a binomial bound. Re-bump after #68.

## 0.13.0 (2026-11-26)

Pre-registered bar committed into the stamped freeze, issue #63 (freeze side; verdicts follow in a later release). MINOR: a library module, `freeze --bar FILE`, a report section. No protected file, no record schema change, no score change, no gate. #56, #59 and #68 also bump the version: whichever merges later re-bumps (main is held at 0.11.0 until #68).
- The bar goes to `ledger/bars/<prev_manifest_sha256>.<chip>.json`, committed just before the stamp: the name ties it to one freeze, and the manifest's `git_parent` (RFC 3161 and OTS) covers it by git object hashes. Fields: metric (`mdape_pct`, `p90_abs_pct`), `at_most`, threshold (0, 1000], predictor, suite, the scorer's cell, `min_n` >= 30, `min_families` >= 5. Bad values, duplicate keys, deep nesting, another suite and a tier that is not the chip's (an unknown chip has none) are refused in one line before the ledger is touched. A bar file that git does not commit (an ignore rule) stops the freeze.
- On any failure between the bar write and the stamp (commit refused by a hook, stamp failed, exception, Ctrl-C), the freeze puts the ledger checkout back as it was: the local bar commit is undone, the index unstaged, a file it wrote removed; a pushed commit is never touched. A freeze killed in that window leaves an unpushed bar commit at the tip: the next freeze with another bar, or none, names it and prints the undo (`git -C <ledger checkout> reset --keep HEAD~1`); the same bar resumes.
- `ledger/bars` is part of `ledger_inputs_sha256`. The report section lists bar files ("(not verified)") and prints no PASS or FAIL. `scripts/rescore.py` does not compare `preregistered_bars`, so older reports keep their status. Tests in `tests/test_issue63_prereg_bar.py`.

## 0.14.0 (2026-11-26)
Per-family medians in the report, issue #61 part B, first half (part of). `chipcast.family_deltas`: one table per scored cell and predictor, built from the scorer's own rows and shown only if its n, median and G equal the cell's; held-out ids dropped before any value is read; mixed suites refused. No `score.py` change, no ledger write, no settled-score change. Side-by-side difference and scope lines follow in a second PR. Tests in `tests/test_issue61_family_deltas.py`. Open PRs that bump too: whichever merges later re-bumps.

## 0.15.0 (2026-11-26)

`chipcast try`, issue #65, part B1 (part of): the read-only command `python -m chipcast.try_loop` / `chipcast try` (`--candidate`, `--baseline`, `--chip`, `--ids`, `--ledger-root`), no file opened for writing. Every result prints the ledger it read (path, commit, `dirty`, branch, freshness against the local `origin/ledger`, never fetched); a verdict word only when the data is a clean checkout of the `ledger` branch that the local `origin/ledger` ref also has (not ahead, ref present, git calls succeeded), otherwise `UNVERIFIED SOURCE`. Exit 0 verdict, 2 error, 3 INCOMPARABLE, 4 INSUFFICIENT, 5 UNVERIFIED SOURCE. INSUFFICIENT prints no p bound. The attempts log and the 5-attempt cap arrive in B2. Whichever of #68, #78, #79 merges second re-bumps.

## 0.16.0 (2026-11-26)

`chipcast try`, issue #65, part B1b (part of): git reads run in a fixed environment (no `GIT_*` variable, no global config, fsmonitor off), `git` missing from PATH gives one line and exit 2, the provenance line names the repo commit and dirty state the hardware cards come from, the unit-error line names the row and the side (baseline or candidate) and echoes no value, a closed stdout pipe exits quietly. The help text and the output say that agreement is with the LOCAL `origin/ledger` ref, which can be moved by hand, so a verdict is not proof against the server; a tag named like that ref no longer stands in for it; replace refs or a grafts file give `UNVERIFIED SOURCE`. The environment is fixed with `patch.dict(os.environ)` around `Ledger._git` (process-wide for each call; the command is single-threaded; `ledger.py` is untouched). Whichever of #68, #79, #80, #56, #59 merges first may force a re-bump. The four command-error tests that moved out of the B1 PR (line budget) are added back unchanged.

## 0.17.0 (2026-11-28)

Per-family medians, second half, issue #61 (part of): a side-by-side table for two predictors of one heading, with a difference column. Difference = first minus second, in percentage points, computed from unrounded medians (can differ by 0.1 from the printed values); printed for a family only when both predictors have rows from the same run and the same workloads with the same counts, else `n/a` and the reason. Under each table: G per predictor as "N of 21 in suite v0", and a scope line (how many of the predictor's settled rows are in this cell, which other `instr_match` cells hold the rest, and whether they have a table here); the scope line names the tier too, and states nothing about where else in the report those cells appear). "No rows in this cell" is told apart from "no rows". The side-by-side table keeps the build-time invariant (rows, median, family count equal the cell's, else "Not built"). Every value read from a file is printed through one single-line token function. No `score.py` change, no ledger write, no settled-score change. Suite is still inferred from workload ids until #56. Tests in `tests/test_issue61_family_deltas_b.py`. #68 (0.16.0), #79, #80, #81, #56 and #59 also bump: whichever merges later re-bumps.

## 0.18.0 (2026-11-28)

dtype table and shape checks, issue #70 (part of). `src/chipcast/workloads.py` has one dtype table (`DTYPES`: bytes per input element, bytes per GEMM output element, card peak field). `int8` GEMM now works: 1 byte per input, 4 bytes per output (`torch._int_mm` writes int32), peak `peak_tflops.int8`. `fp16` and any other dtype raise one `ValueError` that names the supported dtypes (`bf16, fp8, int8`); the predictors turn it into an abstention instead of a `KeyError`. No fp16 peak is added: the cards have none, and the whitepaper rate depends on the accumulate type. `attn_decode` with a dtype other than bf16 or none is refused (the error names issues #73 and #83): `bench/attn_decode.py` always measures a bf16 KV cache, so an fp8 or int8 row would be scored against the wrong measurement. `attn_decode` bf16 keeps main's bytes and peak. A shape value must be a positive whole number (0, negative, 1.5 and non-numbers are refused; whole floats such as 16.0 are accepted). No v0 or v1 prediction changes (pinned values in the tests). Not covered: schema-time dtype rejection, the CLI `error:` line, suite file checks (list-shaped and empty suite), the bench mirror `bench/common.py`, int8 bench families and a non-bf16 KV bench (#73, #83). Tests: `tests/test_issue70_dtypes.py`.

## 0.19.0 (2026-11-28)

GPU-busy gate, issue #71, part 1 of 2: the new stdlib module `bench/gpu_busy.py`. `gate()` reads GPU 0 (`utilization.gpu`, `memory.used`) up to three times about 1 s apart and returns `idle`, `busy`, `busy_overridden` or `not_checked` (plus `not_checked_overridden`). Limits: util 10 %, memory 1536 MiB, the highest readable value decides. Every readable value is kept: a busy sample is never erased by a later timeout or `[N/A]`. `idle` needs every sample fully read; anything else is `not_checked`, and `busy` and `not_checked` are refusals by default. Limits that are nan, infinite, zero, negative or not numbers raise `ValueError`. Not wired into `run_suite.py` yet (part 2). Tests: `tests/test_issue71_gpu_busy.py`, CPU only, fake reader.

## 0.20.0 (2026-11-28)

GPU-busy gate, issue #71, part 2 of 3. `bench/run_suite.py` runs the 0.19.0 gate before it measures (inside `run()`, only when `main` asks, so direct callers and the freeze-order test never read the host GPU). A busy GPU (util over 10 % or memory over 1536 MiB, any readable sample) exits 6 with no measurement. A GPU that cannot be read exits 6 too. `--allow-busy-gpu` and `--allow-unchecked-gpu` run anyway. Four additive optional `EnvInfo` fields, absent on older lines: `pre_gpu_util`, `pre_mem_used_mib`, `gpu_gate` (`idle`, `busy_overridden`, `not_checked`) and `contaminated`. `Measurement` now rejects a line with `env.contaminated` true, `gpu_gate` `busy_overridden` or `not_checked`; `settle` validates every line with it, so its check 5 names the reason and the run is not scored. `run_suite.py` still writes those lines, and every stored row and old line without the fields still validates. Limits: `--gpu-max-util`, `--gpu-max-mem-mib` or the env vars read on the PC; bad values are refused. Exit 6 is shared with `modal_app.py` (`STORE REFUSED`); Modal is out of scope. Tests: `tests/test_issue71_gpu_busy_wiring.py`. Part 3 adds the `pc4090.sh` owner hook, the `gpu_busy.py` command line and the docs. Not run: a real busy or idle 4090.

## 0.21.0 (2026-11-28)

GPU-busy gate, issue #71, part 3 of 3. `runners/pc4090.sh` runs an optional owner command from `CHIPCAST_GPU_GATE_CMD` before any copy (non-zero exit: exit 6), and its dry run prints the gate line (it reads no GPU). `bench/gpu_busy.py` gets a command line (`--allow-busy-gpu`, `--allow-unchecked-gpu`, `--gpu-max-util`, `--gpu-max-mem-mib`; one JSON line; exit 6 on a refusal). `docs/HOW-TO-USE.md` section 5.2 documents the gate: only GPU 0 is read, the limits and their env vars are read on the PC (a variable set on the Mac does not travel over ssh), exit 6 is shared with `modal_app.py`, Modal is out of scope. Tests: `tests/test_issue71_gpu_busy_cli.py`. Not done: a real run on the 4090.

## 0.22.0 (2026-12-05)

Whole-model decode, issue #88. New workload kind `llm_decode` and suite `llm1` (`src/chipcast/llm_suite.py`, `suites/llm1.yaml`): FLUNG 8B BF16 (`black-forest-labs/flung-8b@38e2406e`), settings default (64 steps, early stop 4) and fast32es (32, 4), six prompt classes of the real-24 set, metrics `tok_s` (higher is better) and `ttft_ms`. The byte tally comes from `config.json` and matches the safetensors file within 0.1%. New candidate predictor `decode_budget`: forward time = max(GPU bytes over spec bandwidth plus a small-kernel floor, host launch time) plus an overlap loss; per prompt prefill chunks, then per block forwards x (forward + sampler) plus one commit forward; 80% interval from a seeded Monte Carlo (4000 draws) over stated priors. It abstains on `autoregressive` and on a prompt plus budget over the 16384-token context (long_ctx). Kernel kinds keep metric `time_ms`. The old `PREDICTORS` registry is unchanged; `LLM_PREDICTORS` holds the new one. Tests: `tests/test_issue88_llm_decode.py`. No runner or settle path for `llm_decode` yet.

## 0.23.0 (2026-12-05)

Contract for outside harnesses, issue #91 (CC1). `chipcast schema-export [--out DIR]` prints or writes the JSON Schema of `Measurement` and `Workload` (`$id` `chipcast.measurement/v1` and `chipcast.workload/v1`, sorted keys, `by_alias`). `chipcast check-run --file F --freeze-id ID` reads a measurement JSONL and writes nothing (no ledger entry, no file, no network): each line goes through `Measurement`, then `freeze_id`, `freeze_sha` (the ledger commit that holds the manifest, the value `check_launch` gives), `workload_id` (one of the frozen predictions) and `chip` are checked against the freeze; a repeated (run_id, workload_id) fails. One line per problem (`line N: field: reason`), exit 1 on any problem. New module `src/chipcast/contract.py`; it reuses `_load_predictions` from `settle.py` and `Ledger.commit_for_path` and edits neither. Tests: `tests/test_cc1_contract.py`. CC2 also bumps: whichever merges later re-bumps.

## 0.24.0 (2026-12-05)

Held-out ParityBench workloads, CC2. New generator `src/chipcast/pb_suite.py` and two suites. `suites/pb1.yaml`: three bf16 GEMV probe rows at FLUNG 8B shapes (`pb1.decode_gemv.9600x3584`, `3584x9600`, `3584x3584`; m=1, same convention as `v1.decode_gemv.5120x25600`), none in another suite. `suites/pb1llm.yaml`: six `llm_decode` rows, FLUNG lanes `flung-default` and `flung-32es` x families `inventory`, `gpuqueue`, `kvtxn`, metric `answer_ms` (lower is better); prompt and reply sizes are assumed planning numbers. `llm_suite.METRICS` gains `answer_ms`; suite llm1 keeps its two metrics and 24 rows. `decode_budget` returns the total per-prompt time in ms for `answer_ms` through the new `one_prompt_timed` (`one_prompt` keeps its two values); llm1 predictions are unchanged (pinned in the tests). Tests: `tests/test_pb1_heldout_suites.py`. Not done: a runner or settle path for these rows.

## 0.25.0 (2026-12-05)

Qwen lanes, CC4. `decode_budget` gains an autoregressive branch (`decode_style: ar`, `src/chipcast/predictors/ar_decode.py`) for `answer_ms`: first-token time plus per-token decode time plus a stream tail, priors from the qwen4-inference E1 rows, 80% interval from a seeded Monte Carlo. New suite `suites/pb1qwen.yaml`: six rows, lanes `qwen-nospec` and `qwen-mtp2` x families `inventory`, `gpuqueue`, `kvtxn`. FLUNG rows and llm1 predictions unchanged (tests). New test file `tests/test_cc4_qwen_ar.py`.

## 0.26.0 (2026-12-05)

ParityBench protocol v2 lanes, issue #97. New suites `suites/pb2qwen.yaml` (lanes `qwen-nospec`, `qwen-mtp2`) and `suites/pb2llm.yaml` (lanes `flung-default`, `flung-32es`), families `inventory`, `gpuqueue`, `kvtxn`, metric `answer_ms`, `max_new_tokens` 1024. Prompt tokens are the v1 measured medians plus the 18 tokens of the v2 instruction; reply ranges follow the rule in `prompt_basis`. `pb_suite.py` shares one row builder per model; the v1 suites and their predictions are unchanged (tests). No predictor change. New test file `tests/test_issue97_pb2_suites.py`.

## 0.27.0 (2026-12-05)

Host-to-device copies, issue #83 part A. New workload kind `copy_h2d` (params `bytes`, `pinned` 0 or 1, optional `family` `copy_h2d.pinned` or `copy_h2d.pageable`; a missing or wrong param fails schema validation). New optional card field `pcie_gb_s` (per direction, outside `iter_fields()`); the RTX 4090 card gets 31.5 GB/s (PCIe 4.0 x16) and `card lint` demands it for rtx4090. `spec_roofline` picks the bandwidth by kind (`workloads.bw_field`): `copy_h2d` 12.3e9 bytes on rtx4090 = 390.5 ms; the same bytes as `copy` stay 24.40 ms. `roofline_floor` and `eff_transfer` abstain on `copy_h2d`; `wave_scaling` scales it by the PCIe ratio. New test file `tests/test_issue83_copy_h2d.py`.

## 0.28.0 (2026-12-05)

Issue #83 adds a bf16 `attn_prefill` roofline for full-sequence and causal attention. The RTX 4090 prediction for 56 heads of width 128 and 74,300 tokens is 958.13 ms for one non-causal sequence.

## 0.29.0 (2026-12-05)

llmfit as a wrapped tool, issue #16. New baseline predictor `llmfit_estimate` (`src/chipcast/predictors/llmfit_estimate.py`, registry `loop.WRAPPED_PREDICTORS`): it reads frozen llmfit 1.1.20 JSON per row (the `plan` file gives tok/s from `run_paths[gpu]` or `run_paths[cpu_offload]`, the `info` file gives the confidence label) and checks each file's sha256 against the workload params. `estimated` rows get the point with the house 80% band (`intervals.band`: assumed +-25% on Ada until 10 settled errors); `measured_*` rows abstain ("measured, not a prediction"); `calibrated` rows abstain with check `mode` (llmfit fitted them to target-chip runs, so they are not zero_shot); pp512 abstains (llmfit makes no prompt-speed claim). New suite `suites/oref_h2.yaml` (`src/chipcast/llmfit_suite.py`): the 35 rows of the offload referee's stamped H2 manifest (sha256 `7e12803d`) x metrics `tok_s` (tg128) and new `pp_tok_s` (pp512, higher is better). The manifest and the 41 raw files sit in `research/llmfit/h2/`. On rtx4090 the predictor reproduces all 35 frozen tg128 values. No llmfit run, no dependency, no ledger write. Tests: `tests/test_issue16_llmfit_estimate.py`.

## 0.30.0 (2026-12-05)

CUDA-graph replay timing, issue #41 part 1. `bench/run_suite.py --timing graph` captures K calls in one CUDA graph, times each replay with CUDA events and divides by K and the divisor; K makes one replay last about 1 ms and is at least the pool length (at most 4096). Graph-timed lines carry the new optional fields `timing: cuda_graph/v1` and `graph_calls`; event-timed lines keep the old shape. `Measurement` refuses graph-timed lines, so `settle` never compares them with event-timed predictions. `launch.py` builds `launch.graph` (params `mode: graph`). New test file `tests/test_issue41_graph_timing.py`.

## 0.31.0 (2026-12-05)

CUDA-graph replay timing, issue #41 part 2. `scripts/noise_floor.py --files A B` compares two local runs of one timing method and refuses a mixed run or two methods (`noise_floor.timing_of`, `same_timing`). New suite `g1` with the workload `launch.graph` (100 empty adds in one graph, timed by events). `bench/graph_check.py` checks graph against eager outputs on the GPU. `docs/NOISE-FLOOR.md` gets the 4090 event-vs-graph result: graph P90 gap 1.8% vs 58.4% on the 23 rows under 0.1 ms; rows over 1 ms within 3.5% (pre-registered limit 2%), so event timing stays the default. New test file `tests/test_issue41_graph_compare.py`.

## 0.32.0 (2026-12-05)

Host-to-device copy bench, issue #83 part C. New bench `bench/copy_h2d.py` (host tensor pinned or pageable, `dst.copy_(src, non_blocking=True)`, CUDA events). No CUDA device or a failed pinned allocation is a `Skip`, never a fallback. New suite `suites/h2d1.yaml` (generator `chipcast.h2d_suite`): 22 rows, pinned and pageable, 1 MiB to 1 GiB in powers of two. `run_suite.py` reads the PCIe link (`pcie.link.gen.current`, `pcie.link.width.current`, `.max`) while copies run and stores it in four optional `EnvInfo` fields (`loaded_pcie_link_gen`, `loaded_pcie_link_width`, `pcie_link_gen_max`, `pcie_link_width_max`); a link below its max prints a `PCIE` note. The freeze-order guard (`freeze_order.guarded`, `common.needs_freeze`) refuses any `copy_h2d` row or `h2d1` id that no earlier freeze covers, on the run side and the store side; held-out semantics are unchanged. `runners/pc4090.sh` takes the suite from `CHIPCAST_SUITE` (default `v0`). New test file `tests/test_issue83_copy_h2d_bench.py`.

## 0.33.0 (2026-12-05)

Hybrid bench timing, issue #41 (WP8b). `bench/run_suite.py --timing hybrid` times every row with CUDA events and re-times a row with CUDA-graph replay (`cuda_graph/v1`) only when its event median is under `--hybrid-max-ms` (default 0.18 ms); each row logs its method on stderr. `scripts/noise_floor.py --files A B --per-row` (`noise_floor.compare_by_timing`) pairs rows by their own method and lists rows timed differently, never comparing them. The default stays events. `docs/NOISE-FLOOR.md`: on two runs 31 min apart the 23 short rows give a P90 gap of 1.1% (events 16.7%), and rows over 1 ms stay on events. New test file `tests/test_issue41_hybrid_timing.py`.

## 0.34.0 (2026-12-05)

Copy workloads reject boolean byte counts, and host-to-device copies reject boolean pinned flags and infer their family from the validated flag. Attention prefill rejects dimensions above 2³¹ before roofline estimation.

## 0.35.0 (2026-12-05)

Offload kinds, issue #83 (RECOMMENDATION change 1). New kind `nvme_read` (params `bytes`, `direct` 0 or 1, families `nvme_read.direct` and `nvme_read.buffered`): one read of `bytes`, no FLOPs; its bandwidth is a host number (`bw_field` = `nvme`), so `spec_roofline` and `roofline_floor` abstain until a host profile holds it. New kind `moe_offload_decode` (one decoded token of a MoE model with experts partly in host RAM; params `expert_bytes`, `dense_bytes`, `resident_share`, `cpu_share`, `moe_cache_mib`, `metric` tok_s or pp_tok_s): `workloads.offload_bytes` splits the token's weight bytes into VRAM, host RAM read by CPU experts, and PCIe uploads; `analytic` refuses it, so every single-call predictor abstains. Both kinds join the freeze-order guard (`FREEZE_FIRST_KINDS`). New test file `tests/test_issue83_offload_kinds.py`.

## 0.36.0 (2026-12-05)

Offload referee as a wrapped tool, issue #83. New predictors `oref_offload` (candidate) and `oref_llmfit` (baseline) in `predictors/oref_frozen.py` (registry `loop.OREF_PREDICTORS`): each reads one arm's frozen tok/s for a row from the referee's stamped `oref.manifest/v1`, checked against the sha256 in the workload params; labels other than `estimated` abstain. New module `chipcast.oref_suite`: suite registry `SUITES`, generator (offload rows become `moe_offload_decode` with tier params from the referee's pinned GGUF geometry, in-VRAM rows `llm_decode`; ids `oref.<row_id>.<metric>` as `oref settle --chipcast-out` writes them) and `rebind`, which moves referee measurement lines to a chipcast freeze after checking their referee freeze and sha. First suite `oref_ob1` (the referee's offload_budget v1 freeze, data in `research/oref/`); its rows were measured before any chipcast freeze, so they stay unstored. Every `oref_*` suite row is freeze-first. New test file `tests/test_issue83_oref_frozen.py`.

## 0.37.0 (2026-12-05)

Suite `oref_blind` (issue #83): the offload referee's blind grid `oref.w3.blind_grid.v1` (33 rows x tg128, pp512; stamped 2026-12-05T14:02:33Z) as 66 workloads, arms `offload_budget@0.1.0:roofline` (`oref_offload`) and `llmfit@1.1.20:as_shipped` (`oref_llmfit`). Data in `research/oref/w3-blind-grid/`. Offload rows of dense models (`-ngl` below the layer count) stay `llm_decode`: `moe_offload_decode` needs experts. New test file `tests/test_issue83_oref_blind.py`.

## 0.38.0 (2026-12-05)

Host-link term for `copy_h2d`, issue #83 (WP6E). New host profile `hosts/pc4090.yaml` (schema `chipcast.host/v1`, loader `chipcast.hosts`): the measured link of the PC that holds the RTX 4090 (gen 4 x8, WSL lane) and its H2D and D2H rates, pinned and pageable, with run id and raw sha256. `cards/rtx4090.yaml` keeps the chip spec (x16, 31.5 GB/s). New candidate predictor `host_link` (registry `loop.HOST_PREDICTORS`): bytes / the profile's H2D rate for the row's mode; other kinds and chips without a profile abstain; its records name the profile in `inputs.dst_card`. `spec_roofline` is unchanged. New runners `runners/pc_clone.sh` and `runners/pc_clone_wsl.sh`: a fresh PC clone with its ledger from a git bundle, so freeze-guarded rows run with no hand setup. New test file `tests/test_issue83_host_link.py`.

## 0.39.0 (2026-12-05)

`oref_suite rebind` now needs `--run-id` and writes it on every line, keeping the referee job id in `provider_job.job_id`. Settle refuses a line whose `run_id` is not the run file's, so referee lines (one job id each) stored under one run id failed `workload_env` on every line. `rebind` also refuses a workload with two lines (settle refuses both) and a freeze id of another suite. New test file `tests/test_issue83_rebind_run_id.py`.

## 0.40.0 (2026-12-05)

`freeze --bar` refuses a bar that can never be met: when the bar's suite holds fewer workload families of the bar's kind than `min_families`, `prereg.bar_file` raises `BarError` before anything reaches the ledger (new `prereg.suite_families`). Example: kind `copy_h2d` has 2 families (`copy_h2d.pinned`, `copy_h2d.pageable`), so an h2d1 bar with `min_families` 5 stays INSUFFICIENT for any number of runs. Stamped bars are unchanged. New test file `tests/test_issue83_bar_families.py`.

## 0.41.0 (2026-12-05)

Suite `oref_h1` (issue #83): the offload referee's H1 grid `oref.wp10.h1.v1` (44 offload rows x tg128, pp512: 21 MoE static, 19 dense `-ngl` split, 4 MoE cache; 10 models; depth 0 and 2048) as 88 workloads, arms `offload_budget@0.1.0:roofline` (`oref_offload`) and `llmfit@1.1.20:as_shipped` (`oref_llmfit`). Data in `research/oref/wp10-h1/`. No in-VRAM control rows, so kind `all` holds offload rows only. New test file `tests/test_issue83_oref_h1.py`.

## 0.41.1 (2026-12-05)

Docs only (fresh-user test, issue-free): README quick start now states the measured `make gate` time (5:44 on an Apple M2 Pro, was "about 4 minutes"), says no GPU is needed for the quick start. `uv.lock` now carries the project version 0.41.1: it said 0.40.0 while `pyproject.toml` said 0.41.0, so every `uv run` printed `Uninstalled 1 package` and `Installed 1 package` (measured: the lines are gone on the second run after the fix).

## 0.41.2 (2026-12-05)

Docs only (fresh-user test): the README contributing section now says every pull request, even docs-only, needs a patch bump in `pyproject.toml`, a `## <version>` CHANGELOG heading and `uv lock --offline`, and quotes the two `acceptance` failure messages.

## 0.42.0 (2026-12-05)

Control-subset drift (issue #62 step 2): `chipcast.control_drift` (control gap of a start and an end pass, noise floor from between-session pairs, flag) and `scripts/control_drift.py`; report section `control_drift_section`. On the 4090: floor 0.056% over 10 pairs, WP8b job 1 drift 0.073% (flag), job 2 0.035%. Write-up in `docs/NOISE-FLOOR.md`. New test file `tests/test_issue62_control_drift.py`.

## 0.42.1 (2026-12-05)

Docs only (G4 release check). New `docs/OFFLOAD-AND-TIMING.md`: the kinds `copy_h2d`, `attn_prefill`, `nvme_read` and `moe_offload_decode`; the wrapped predictors `llmfit_estimate`, `oref_offload` and `oref_llmfit`; `host_link` (descriptive, calibrated in substance, its cell INSUFFICIENT); opt-in graph and hybrid timing with the measured bars; and the 5 Dec 2026 RTX 4090 results with sources: blind-grid cell `oref_offload` `moe_offload_decode` FAIL (22.49%, n 30), H1 grid bar MET (13.88%, n 84). README status line now names the current version (it said 0.1.0) and links the page. No code, test or ledger change.

## 0.42.2 (2026-12-05)

Docs only. `CLAUDE.md` and `DECISIONS.md` now match the 22 Nov 2026 rule: agents may post `/approve <sha>` and merge once tests and gates pass (the owner, 5 Dec 2026: internal home app). Push to main, force push, PR review, the protected approval comment and spend config writes stay forbidden. No code change.

## 0.42.3 (2026-12-06)

Docs only. The README status line named 0.42.1; it now names the current version, 0.42.3. This entry and the patch bump exist because every pull request needs a version bump (the `acceptance` check failed on 0.42.2 -> 0.42.2). No code change.

## 0.43.0 (2026-12-06)

Issue #41, part 1 of 3: the per-kernel floor as a predictor term. New candidate predictor `kernel_floor`: the `spec_roofline` time plus `kernels` x a per-kernel floor, 8.1 us for event-timed rows and 0.8 us for graph replay (the measured `launch.empty` floors of #41). `spec_roofline` is unchanged. `analytic()` knows the ggml block formats `q8_0` (34 bytes per 32 weights) and `q4_k` (144 bytes per 256) for kind `gemv`. New suite `c4q` (51 rows, 6 families). No ledger change.

## 0.44.0 (2026-12-06)

Issue #41, part 2 of 3: quantized decode GEMV bench. `bench/quant_gemv.py` runs Q8_0 and Q4_K GEMV as one fused Triton kernel each over ggml block bytes (split layout, same bytes per weight) and FP8 e4m3 GEMV through `torch._scaled_mm` at m = 1. Every build checks 64 output rows against the NumPy dequantized FP32 reference in `bench/quant_ref.py` before timing; a failed check is a `Skip`.

## 0.45.0 (2026-12-06)

Issue #41, part 3 of 3: `bench/quant_check.py` (3 shapes x 2 seeds per format against a dequantized FP32 reference, gguf-py when installed, plus a corrupted-scale negative control); `bench/run_suite.py` routes gemv rows with dtype fp8, q8_0 or q4_k to `quant_gemv`; `scripts/c4_predictions.py` prints `spec_roofline` and `kernel_floor` for every c4q row.
