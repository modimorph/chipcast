# Plan status

How the repository performs against its plan, as of 20 Nov 2026 at the release commit that carries the tag `v0.1.0` (`ledger` at the commit named in the README table marker). The plan is the v3 design (with v2 for the unchanged parts); `docs/PLAN-ERRATA-V3.md` lists where the build chose differently. Sections 1 to 3 and the go/no-go table were written on 18 Nov and re-read on 20 Nov: where a later commit changed a fact, the line says so. Every claim below is true of the code at that commit or of the ledger at that commit.

**Summary.** Build steps S0 to S17 are done. Version `0.1.0` is tagged (`v0.1.0`, 20 Nov 2026) and the build phase is over: a change to `main` now needs an issue, a pull request, the owner's `/approve <head sha>` comment, a merge and a version. Two chips are measured: the own RTX 4090 (two loops, tier T0, calibration data) and one rented H100 SXM on Modal (tier T1, one chip). There is **no headline**: go-bar item 1 prints FAIL because run `h100-20261120a` (110 rows, `order_witness: self`, a launch bug fixed in `4d253df`) stays on the append-only ledger beside the scored run `h100-20261120b`. The H100 predictors miss the 20% bar (MdAPE 29.1% for `wave_scaling` gemm, 31.6% for `spec_roofline`). The tag was set with some lines still open in issues 2, 7, 17 and 33 (the owner's decision, 20 Nov 2026); they carry to v0.1.1 and are listed in `CHANGELOG.md`.

Checks run for this document: `make gate-build` green on the release commit (the build phase allowed protected-path edits; `make gate` cannot pass on a commit that edits a protected path); CI `gate` and `release` green on the same commit; `chipcast verify` (`check_ledger`) green on the real ledger; the attribution scan over all history prints nothing and every author and committer is `modimorph`. Issues 17, 7, 33, 11 and 2 (20 Nov) hardened the ledger checks, the report, the spend gate, the CLI and the gates, added the research scaffold and settled the H100; each issue lists its open lines.

## 1. Build steps S0 to S17

Evidence is a commit on `main` or a run or commit on the `ledger` branch. Review fixes after a step are listed in section 4.

| Step | What | State | Evidence |
|---|---|---|---|
| S0 | Preconditions logged: repo, $5 Modal, sources move, no auto-merge, hashes to sigstore and OTS | done | `DECISIONS.md` "S0", commit `d013385` |
| S1 | Scaffold, secret hygiene, hooks, repo, branch-protection probe, orphan `ledger` branch | done. Platform branch protection is unavailable (HTTP 403 on the private plan) | `8b26803`, `d013385`; ledger `77d0281` |
| S2 | Upstream reading by pinned ref, no full clones | done | `d013385`, `docs/upstream-reading.md` |
| S3 | Schema models and tests | done | `05931ab` |
| S4 | Witness (RFC 3161, OTS), ledger worktree, freeze, settle | done | `d016e90` |
| S5 | Five hardware cards with sources, `card lint` | done | `25dfb8a` |
| S6 | Predictors, preconditions (fail closed), suite v0 (56 workloads) | done | `9bb5a7d` |
| S7 | Bench kit with an untimed profiler pass; 4090 trace probe (grid and block are in the trace) | done | `54a34bd` |
| S8 | Runners; Modal provider-time field read from client source; app-name binding | done, with the Modal body never run | `f0d6c5d` |
| S9 | Score, report, spend; INSUFFICIENT rule; bootstrap and Wilson intervals; 4090-first gate | done | `56129f5` |
| S10 | Gates and `make gate`, `version.py` | done | `d948863`, `3a8e606` |
| S11 | CI workflows (gate, acceptance, approval, ledger, release) | done. `acceptance` and `approval` ran only on a throwaway PR. On 20 Nov `approval` was limited to pull requests and `/approve` comments, and `ledger` runs gitleaks over the whole ledger history | `2e70b4e`, `27a166e`, `551f78e` |
| S12 | `UPSTREAMS.md` (29 rows; modal, rapidfuzz and habitat were corrected by appended rows on 20 Nov) and `NOTICE` (now packaged in the wheel and the sdist) | done | `707e20d`, `3f2e63a` |
| S13 | First real loop on the 4090: freeze, run, settle, report, card update | done | `3a203e4`, `1ff1c9f`, `30b0b28`, `6be86a6`; ledger run `rtx4090-20261118a` |
| S14 | Sources move to JSONL (150 lines), dedupe key, view renderer | done | `cc1f15b`, `587f19e` |
| S15 | First cross-chip settle: H100 on Modal, up to $5 | done, with a flaw. Freeze `v0.h100_sxm.20261120T125411` (110 predictions, 58 abstentions). Run `h100-20261120a` settled self-witnessed (launch bug); run `h100-20261120b` settled provider-witnessed and is the scored one. `modal app list --json` was read against real apps; `created_at` survived the stop for at least one hour. Spend $0.06 of $5 | `523ee21`, `c5ffea5`, `4d253df`, `3abe2b9`, `9a8190d`; ledger runs `h100-20261120a`, `h100-20261120b`, report `v0.1-h100` |
| S16 | The research-intake workflow scaffold with a dry-run report | done 20 Nov 2026. `SKILL.md` and `scripts/reinforce.py` (steps 0-3, dry run) beside `dedupe.py`; the dry-run report is `research/runs/2026-11-20-cbdabc8.md` (6 candidates, 1 exact duplicate, 1 idea duplicate, 2 new, 2 issues it would open, 61 same-idea pairs judged). Steps 4-9 of the skill are not scripted. The "Adapted from" scan now reads every tracked text file | `cc1f15b`, `cbdabc8` |
| S17 | Version: `CHANGELOG.md` heading, tag `v0.1.0` | done 20 Nov 2026. `CHANGELOG.md` with a Known limits section; the heading reads `## v0.1.0 (2026-11-20)` so that `release.yml` does not tag by itself; the annotated tag was made by hand after every check | `git ls-remote --tags origin v0.1.0` |

The plan says v0.1 is done when: `make gate` is green on `main` (yes, as `make gate-build` while the build phase allowed protected-path edits); `ledger.yml` is green on `ledger` (yes); S13 and S15 are settled (yes; S15 with the self-witnessed first run, see the summary); S16 produced a dry-run report (yes); the tag exists on `origin` (yes). v0.1 is done, with the known limits in `CHANGELOG.md`.

## 2. Go / no-go bar (end of week 12, about 16 Feb 2027)

Open-sourcing needs every line. States: **met**, **not yet** (measurable and failing or incomplete), **not measurable yet** (the data does not exist). Every bar applies only to cells that are not INSUFFICIENT, and each is reported as a point, a 95% interval and n.

| # | Item | State | Why |
|---|---|---|---|
| 1 | Integrity: every settled target record has a verifying freeze token, a provider start time after it, a verifying end stamp, an upgraded OTS proof on every headline manifest, intact hash chains; any target record with `order_witness: self` is no-go | **FAIL** | The report prints `go-bar item 1: FAIL (110 target records)`: run `h100-20261120a` settled with `order_witness: self` (launch bug) and stays on the ledger. Run `h100-20261120b` is provider-witnessed. Hash chains are intact (`check_ledger` OK). `chipcast ots-upgrade` stored the upgraded 4090 proofs on 20 Nov, and `check_ledger` reads them offline as "attested (not verified against a block)"; `ots verify` was not run. The H100 manifest proof is stamped, with its Bitcoin confirmation still to come |
| 2 | Volume: at least 300 settled target records; at least 40 each on H100, H200, B200; at least 20 on B300 | not yet | 220 settled H100 records (110 provider-witnessed, 110 self-witnessed and excluded), no H200, B200 or B300. 110 settled 4090 records in two loops (T0) |
| 3 | Zero-shot accuracy, transferable class: MdAPE at most 20% on T1 and 25% on T2 | not yet | One T1 chip. `wave_scaling` gemm MdAPE 29.1% [16.5%, 44.6%] (n=41) and `spec_roofline` all 31.6% [22.6%, 51.9%] (n=44): both above 20%. No T2 cell. The T0 numbers are calibration data and do not count |
| 4 | Calibrated, held-out accuracy: at most 10% on T1 and 15% on T2 | not measurable yet | No calibrated predictor exists. Only the rules for calibration points (freeze and settle) are built |
| 5 | Calibration: 80% interval coverage between 70% and 90% on every tier, with Wilson intervals | not yet | T1 coverage of the 80% interval: 34% [22%, 49%] (`wave_scaling`), 23% [13%, 37%] (`spec_roofline`): both fail the 70-90% bar. No T2 cell |
| 6 | Beats the baseline: MdAPE at least one third below `spec_roofline` on the same records, per tier | not yet | On T1, `wave_scaling` (29.1%) is better than `spec_roofline` on gemm (34.3%) by 15%, not by one third. `eff_transfer` abstained on all 56 H100 workloads |
| 7 | Ranking (diagnostic, derived from absolute predictions): at least 80% on at least 30 non-close pairs per T1 and T2 chip | not measurable yet | No T1 or T2 chip. There is no ranking-only predictor, by design |
| 8 | Reproducibility: two providers agree within 10% median per T1 chip | not measurable yet | One provider route per chip. The second provider is planned for weeks 5 to 8 |
| 9 | Independent check published: one external tool's accuracy claim re-measured | not yet | Planned: the LLMServingSim claim re-checked on our 4090 (weeks 3 to 4). `UPSTREAMS.md` marks it as the target |
| 10 | PR safety: at least 6 invocations; at least 3 adoptions merged; every merged PR has an approval, an acceptance comment, an audit pass, a CHANGELOG entry and a tag | not measurable yet | The pull-request flow starts after `v0.1.0`. The audit step and the research workflow are not built |
| 11 | Budget: December to February at most $1,500; no month over cap; no stray instance over 15 minutes | not measurable yet | No rented spend so far ($0). The window starts in December. The reaper is not built |
| 12 | Feature-gap honesty: FP4 and `tcgen05` rows in a separate table, never in the headline | not measurable yet | Suite v0 has no `feature_gap` workload. The code already excludes that class from headline cells |
| 13 | Secrets: gitleaks reports 0 findings on the full history of both branches before the repo goes public | met so far | `gitleaks git` on 18 Nov 2026: 51 commits, no leaks. Re-run before going public |
| 14 | `eff_transfer` honesty: never in a headline; its in-slice table and abstention count are published as they are | met so far | The first report has a separate rough-prior section: 0 abstentions, no in-slice records. The schema refuses `eff_transfer` as `default` |

Calendar check, week 0 exit: "v0.1.0 tag" met; "50+ settled 4090 records" met (110, two loops; 55 count in n); "50+ H100 records with provider-witnessed order" met (110), but go-bar item 1 still FAILS because of the self-witnessed first run; "`make gate` and `ledger.yml` green" met.

### Tier T0 sanity bar (v2 section 5.5, not a headline)

| Bar | State | Number |
|---|---|---|
| n at least 50 | met | 55 settled |
| Noise floor: median IQR at most 3% | met | median IQR over median is 0.99% across the 56 lines (max 70.4% on one very short workload) |
| MdAPE at most 10% for the measured-card predictor (in-sample) | not measurable yet | That predictor does not exist. The datasheet baseline has 11.5% on the 44-record cell (report `v0.3-rtx4090`) |

Reproduce the noise number:
```bash
git show origin/ledger:ledger/measurements/rtx4090/rtx4090-20261118a.jsonl | python3 -c '
import json,sys,statistics
r=[json.loads(l) for l in sys.stdin]
print(len(r),"lines; median IQR/median = %.2f%%"%statistics.median((x["iqr"][1]-x["iqr"][0])/x["value"]*100 for x in r))'
```
Expected: `56 lines; median IQR/median = 0.99%`.

## 3. Measured results (ledger)

Source: `reports/v0.1-rtx4090.md` and `.json` on `ledger` (commit `cff43cb`). Read it with `git show origin/ledger:reports/v0.1-rtx4090.md`.

- Freeze `v0.rtx4090.20261117T214513`: 55 predictions (`spec_roofline`, zero-shot), 1 abstention (`launch.empty`: a roofline does not apply). TSA time 2026-11-17T21:45:13Z. OTS stamped, proof pending.
- Run `rtx4090-20261118a`: 56 measurement lines, 0 skips, 0 anomalies, exit 0, about 1 minute. 3 lines have an empty `kernels` list (the `copy.*` workloads run in the copy engine and launch no kernel).
- Settlement: 55 of 55 records `ok`, `order_witness: self`, tier T0.

All of this is tier T0: calibration data, never a headline. n is the number of settled records. A cell needs n at least 30 and at least 5 workload families, or it prints INSUFFICIENT.

| Cell (T0, zero-shot, transferable) | n | families | MdAPE [95% interval] | P90 | signed bias | 80% interval coverage [95% Wilson] |
|---|---|---|---|---|---|---|
| all kinds, `instr_match` same | 44 | 13 | 11.5% [9.0%, 16.3%] | 63.6% | -11.5% | 75% [61%, 85%] |
| gemm | 41 | 12 | 13.5% [10.6%, 16.5%] | 64.5% | -13.5% | 73% [58%, 84%] |
| copy | 3 | 1 | INSUFFICIENT (n=3, families=1) | | | |
| all kinds, `instr_match` unknown | 11 | 7 | INSUFFICIENT (n=11, families=7) | | | |
| attn_decode (unknown) | 6 | 2 | INSUFFICIENT (n=6, families=2) | | | |
| gemv (unknown) | 5 | 5 | INSUFFICIENT (n=5, families=5) | | | |

- A negative signed bias means the datasheet roofline predicts a time that is too short: the chip is slower than the datasheet.
- Rank accuracy of the absolute predictions: 98% [97%, 99%] on 772 pairs, with 51 close calls (measured gap under 10%) excluded. The pairs are not independent, so the Wilson interval is optimistic.
- The intervals are over workloads on one chip, not over chips. `n_chips` is 1.
- Card update from this run (stored next to the datasheet values in `cards/rtx4090.yaml`): bandwidth 918.6 GB/s (91.1% of the 1008 spec), dense bf16 165.1 TFLOPS (100.0% of 165.2), dense fp8 337.0 TFLOPS (102.0% of 330.3). The fp8 value is above the datasheet peak. It was investigated before commit: the FLOP count is `2*m*n*k`; the timer is CUDA events, median of 50, IQR under 0.2%; the profiler trace names a real fp8 e4m3 kernel with fp32 accumulate; and the measured SM clock (2595 MHz) is above the 2520 MHz boost clock behind the 330.3 figure, which scales it to 340.1. The clock was read at suite start with the GPU idle, not under load. The note on the field says so.

### 3b. Later results (20 Nov 2026)

- **Second 4090 loop** (freeze `v0.rtx4090.20261120T150226`, run `rtx4090-20261120a`, GPU shared with an idle 4B model server): 55 settled `ok`, none held out (every workload was measured before that freeze). Since score fix `3a17f08` these 55 are repeat runs and are never in n. Report `v0.3-rtx4090` supersedes `v0.2-rtx4090`, which counted each workload twice.
- **H100** (freeze `v0.h100_sxm.20261120T125411`, report `v0.1-h100`): run `h100-20261120b`, 110 settled `ok`, provider-witnessed, tier T1: `wave_scaling` gemm n=41 MdAPE 29.1% [16.5%, 44.6%], P90 61.9%; `spec_roofline` all n=44 31.6% [22.6%, 51.9%], gemm n=41 34.3% [25.7%, 55.2%]. Both under-predict the time (the H100 ran below its spec peaks at a loaded clock of 1215 to 1485 MHz). Every other cell is INSUFFICIENT.
- **4090 fp8 card value:** 334.2 TFLOPS from the second loop at a loaded SM clock of 2565 MHz (99.4% of the datasheet peak at that clock). The card note says: single loaded-clock sample (about 2%); fp8 shapes 319.5 to 335.6 TFLOPS.
- **Spend:** $0.0359 (run a) plus $0.02 (run b) billed against an estimate of $1.71 each; $0.06 of the $5.00 v0.1 cap.

## 4. Review findings

Three senior reviews and two re-review rounds were run. Counts from the review files; fixes from `DECISIONS.md`. Every P0 and every P1 was fixed and has a regression test in `tests/`.

| Review | P0 | P1 | P2 | Fixed |
|---|---|---|---|---|
| S3 to S5 (17 Nov) | 1 | 6 | 11 | P0 and all P1 |
| Re-review of S3 to S5 | 0 | 2 new (N1, N2) | 2 new (N3, N4) | N1, N2, N3, N4 |
| S9 (17 Nov) | 1 | 6 | 12 | P0 and all P1 |
| S12 (18 Nov) | 0 | 2 | 14 | both P1, and at least 3 P2 |
| Total | 2 | 16 | 39 | 2 of 2 P0, 16 of 16 P1, at least 10 of 39 P2 |

- The P2 count is a hand count: the log does not list every P2 as closed or open. P2 items that affect correctness or trust are to be fixed before the tag (decision of 18 Nov 2026). The rest are open.
- What the P0 and P1 findings were, in plain words: an unpinned TSA root (any self-made TSA would verify); a provider record that could be edited after the fact; a calibration leak (a measured workload could still count as "held out"); the same prediction counted twice in n; a spend gate that treated an unknown provider as free; a statistics test that a wrong bootstrap would pass; and ordering by an author-chosen name instead of the TSA time.
- One P1 stays partly open: the author can still start an empty Modal app with the right name after the freeze and run the real job elsewhere. Modal signs nothing. See R13.

## 5. Known risks

Named plainly. IDs follow the plan.

- **R3, transfer across chip generations is not proven.** The simple method (copy a measured percent of peak from the 4090 to Hopper or Blackwell) is known to miss by about 2 to 3 times outside a narrow slice. Hopper and Blackwell issue instructions the 4090 cannot run. So `eff_transfer` abstains outside a slice that has four checks, and every record carries `instr_match` and `slice`. In v0.1 it will mostly abstain, and that is correct. The calibrated path (measure the target once, then predict) is the main path, and it is not built yet. If the go-bar item 6 fails, the honest public result is the ledger plus a negative result.
- **R6, human review checks work the author also graded.** A plausible wrong card number passes every test. The mitigation is a separate CI job that builds acceptance criteria from the diff only and re-fetches the cited pages, two sources per changed card value, an independent review, and a protected-path rule for the gates themselves. Residual: two pages can be wrong in the same way, and a text match cannot judge context (for example a sparse peak cited as dense). The independent review and later measurement are the only backstops. The review step and the acceptance job have not run on a real change.
- **R11, small numbers.** About 40 records per chip, split into cells, give wide intervals. Every cell shows n and a 95% cluster-bootstrap interval over workload families. A cell with n under 30 or under 5 families prints INSUFFICIENT and never enters the README or a bar. In the first report 4 of 6 cells are INSUFFICIENT.
- **R13, a correct stamp proves less than it seems.** A stamp proves that bytes existed by a time. It does not prove that the run used them, that no other prediction was stamped and dropped, or that the author never measured that chip in an earlier unlogged rental. Trust also sits with the sigstore TSA key. So reports say "frozen before this run", never "blind to the chip". Every freeze must be settled or reported as unsettled. Only a chip that cannot be rented at freeze time (tier T3) supports "blind".
- **R15, the approval gate is only as strong as credential separation.** GitHub branch protection is unavailable on the private plan (HTTP 403, 17 Nov 2026), so required checks and reviews are not enforced by the platform. Approval is a comment `/approve <head sha>` by `modimorph`, checked by a script and a commit status. A local guard hook blocks review and merge commands for automated sessions. Residual: whoever holds the maintainer's GitHub credentials can approve. The audit in go-bar item 10 detects that afterwards. Nothing prevents it beforehand.
- **R16, the provider start time may not exist or may not be kept.** The Modal field names (`created_at`, `description`) were read from the client source, not from a real app. How long a stopped app stays listed is not verified. If no provider start time can be read, records settle with `order_witness: self` and fail go-bar item 1. The answer comes with S15.

## 6. What is left

Tracked in the earlier issue tracker, which is not public (see [HISTORY.md](HISTORY.md)). After the tag `v0.1.0` every change goes through an issue, a pull request, the owner's `/approve <head sha>` comment, a merge and a version. Open on 20 Nov 2026 and carried to v0.1.1: issues 2 (R16 +24 h sample; run `h100-20261120a` keeps go-bar item 1 at FAIL), 7 (loaded-clock line; `v0_1_until` and the spend estimate), 17 (an empty Modal app with the right name passes `order`; the legacy OpenTimestamps file shape), 33 (`approval.yml` skipped runs; the loaded-clock sampler), 13 (the guard hook for sessions opened in the parent folder) and 16 (the owner's four decisions). Feature issues 41 to 43 start after the tag.

1. Close the open lines above. The legacy OpenTimestamps shape needs the two test helpers, a third test file that pins the old reading, and `ots.py` changed together in one reviewed pull request.
2. Steps 4-9 of `/chipcast-reinforce` (issue, draft PR, audit, version) are not scripted.
3. `.github/PULL_REQUEST_TEMPLATE.md` does not exist.
4. Open the repository to authors other than `modimorph`: `check_attribution` rejects every other author and committer.
5. `ots verify` against a Bitcoin node is not run.
6. A predictor that reads the measured card fields, and the `calibrated` freeze mode.
7. The reaper. (The monthly "spent vs needed" view exists: `chipcast spend`.)
8. Branch protection: upgrade the plan or make the repository public, then re-run the probe kept in `DECISIONS.md`.
9. The open rough edges listed in [HOW-TO-USE.md](HOW-TO-USE.md) section 14.
10. The open P2 review findings that affect correctness or trust.
11. Weeks 1 to 12 of the calendar: H200 and B200 sessions, adapters, second provider, serving-level suite. See [IDEAS.md](IDEAS.md).
