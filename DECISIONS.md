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

## S3-S4: schema, witness, ledger, freeze, settle (17 Nov 2026)
- `rfc3161-client==1.0.9` stays: it is still the newest release at least 14 days old (uploaded 2026-09-14). No new dependency in S3-S5.
- One network door: `witness.NetIO` (`http_post`, `http_get`, `run`). `RealNet` is the only code that opens a socket or runs `ots` or `modal`. Tests pass a fake that serves a throwaway TSA (`tests/tsa_fake.py`: own key, real DER `TimeStampResp`, settable clock). `tests/test_witness.py::test_only_witness_py_touches_the_network` guards the rule; `ledger.py` also runs `git` (local only).
- Settle rules chosen where v3 is silent:
  - Rented chip without a provider record: the measurement must declare `order_witness: self`. Check `order` passes with the label "not eligible for go-bar item 1". A measurement that claims `provider` without a usable record fails check `order`. A provider record next to a `self` claim also fails.
  - `pc4090` is always `self`; the record is tier T0.
  - Check `measurement_tsa` also requires `t_freeze_tsa <= t_end_tsa` for every record (a weak outside bound for self-witnessed runs).
  - A measurement that has `anomaly` set, belongs to another freeze, or fails the schema fails `workload_env`.
- Schema additions not in v3 text: `Measurement.freeze_id` (settle needs the manifest link; `freeze_sha` stays), `PredictionInputs.expected_instr_class` (settle compares it with the observed kernel class), `Settlement.freeze_id`, `Settlement.precondition_violated`, `Prediction.held_out`. Schema also enforces: slice=in needs instr_match=same and no reasons; slice=out needs a reason; `eff_transfer` only with tier `rough_prior` and only in slice.
- Modal provider-time field names (`App ID`, `Created at`) are UNVERIFIED (R16). S8 must check them against a real run.
- `pyproject.toml` got `[tool.pytest.ini_options]` with the `network` marker and `addopts = "-m 'not network'"`, so `make gate` skips the sigstore smoke test. Run it with `uv run pytest tests/test_witness_network.py -m network`.
- Not run: `ots stamp` against real calendars (only the CLI's file-name contract, `<file>.ots`, was read from `ots stamp --help`). The sigstore smoke test ran once on 17 Nov 2026 (hash of a throwaway file only): stamp granted, chain archived, token verified against the fetched chain.

## S5: cards (17 Nov 2026)
- Sources read on 17 Nov 2026 (pages and one PDF, each under 4 MB, saved outside the repo): NVIDIA Ada whitepaper v2.1 (RTX 4090), H100 and H200 product pages, Hopper in-depth article (SM count, L2), HGX page (B200 and B300, 8-GPU system values), DGX B200 page (B200 bandwidth), Blackwell Ultra article (B300 bandwidth), PTX ISA page (feature flags), RTX 4090 product page (NVLink).
- No number was typed from memory. Derived values carry the derivation in `note`: sparse page value / 2 for dense; 8-GPU system value / 8 per GPU. INT8 is in TOPS in the `*_tflops` field.
- Fields with no source read stay `null`: H200 SM count, L2 and clock; B200 SM count, L2 and clock; B300 SM count (the article says "up to 160, varies by SKU"), L2 and clock; H100 clock (the preview article says "not finalized"); FP4 peak on Hopper and Ada (no FP4 Tensor Core).
- Source conflict kept visible: HGX B300 dense FP4 = 108 / 8 = 13.5 PFLOPS per GPU; the Blackwell Ultra article says 15 PFLOPS dense NVFP4 for the full chip. The card uses the HGX page (same page as B200) and says so in `note`.
- `arch` labels (`sm_89`, `sm_90`, `sm_100`, `sm_103`) are labels: `sm_89` comes from plan40/STATE.json; `sm_103` for B300 is not stated in a source read. Check it on the first B300 run. wgmma on Blackwell is `false` by inference (PTX lists `sm_90a` only).
- `CardField` got an optional `note` field. `chipcast card lint` (also `python -m chipcast.cli card lint`) checks the schema, file name = chip, a URL source and a real past date for every non-null field, null fields carry no source, and numbers are positive.

## Review S3-S5 fixes (17 Nov 2026; review: `chip-sim-research/review-S3-S5.md`)
Each finding is one commit on `build/v0.1`. Every deviation from the review's proposed fix is listed here.

### P0-1: pinned TSA root
- `witness.SIGSTORE_TRUST` pins the SHA-256 of the DER sigstore root (`2aca8fea...d633`, `CN=sigstore-tsa-selfsigned,O=sigstore.dev`) and the exact leaf subject (`CN=sigstore-tsa,O=sigstore.dev`, rfc4514, passed to `VerifierBuilder.common_name`). Read live on 17 Nov 2026 from the `certchain` endpoint; the real-network smoke test (`pytest -m network`) passes with this pin.
- Deviation: the review proposed a `pinned_roots=` parameter. The parameter is a small `TsaTrust(root_fingerprints, leaf_subject)` value, because the leaf subject must be injected for the throwaway test TSA too. Witness functions take `trust=` (default: the pin). `Ledger(..., tsa_trust=)` carries it to `freeze`, `settle_run` and `assert_frozen`, so no production call site passes it. Tests inject through `FakeTSA.trust()`; nothing in the ledger folder can add a root.
- Only pinned roots become trust anchors. A foreign self-signed cert in a chain file is ignored. `archive_chain` refuses a fetched chain with no pinned root (no trust on first use).
- Archived chains are now `sigstore-<date>.crt` (needed for P1-5). Nothing was archived yet on the real `ledger` branch, so no migration.
- Existing tests edited (no assertion weakened): `test_witness.py` and `test_freeze.py` pass `trust=` and read `*.crt` instead of `*.pem`; `tests/ledger_support.py` opens the ledger with the fake TSA's trust.

### P1-1: provider record bound and stamped (part that does not depend on Modal)
- The raw provider answer is stored with its own RFC 3161 token (`ledger/witness/provider/<run_id>.json` + `.tsr`). `settle_run(..., net=)` fetches a missing record through `provider_start(net, ...)`, stores it and stamps it. A raw file with no token, or a token that does not verify for the exact bytes, is unbound: `order` fails and the witness stays `self`.
- `order` also fails when the record's token time is before the start time the record reports (a start time in the future of its own stamp is a forgery).
- `Settlement.provider_raw_sha256` stores the sha256 of the raw file that proved the start (None when no provider proof was used).
- Deviation: `Ledger.store_measurement` still accepts a raw answer with no token (an existing test stores one). The refusal is in settle, which is the gate that matters.
- NOT done, left to S8 (Modal field names are unverified, R16): the runner names the app `chipcast-<manifest sha256[:16]>` and settle requires the provider record's app name to carry that hash (review P1-1 b: an empty app started after the freeze, citing the real job id). Until then this attack is open. Residual risk R13/R16 stays: Modal does not sign its answers, and nothing proves the numbers came from that job.
- Existing tests edited: none. `tests/ledger_support.py` (`World.measure`) stamps the raw record and stores its token.

### P1-4: freeze_id in the prediction path
- Prediction files are `ledger/predictions/<yyyy-mm>/<freeze_id>.<predictor>.json`, as the review proposed. Two freezes in one month on one chip and predictor now work. The same freeze_id (same second) is still refused as append-only.
- Commit order: P1-4 landed before P1-2 because the P1-2 tests need two freezes in one month.
- Existing tests edited: `test_freeze_writes_manifest_stamp_and_pushes` (new expected path) and `test_a_frozen_file_is_never_overwritten` (it asserted the P1-4 bug: a second freeze one hour later had to fail; now the refusal is tested with the same freeze_id). No refusal was removed.

### P1-2: calibration leak
- `Manifest.calibrated_from: [{run_id, workload_id}]` (empty for zero_shot). `freeze` refuses: a calibrated prediction with no `calibrated_from`; `calibrated_from` with nothing calibrated; a run not in the ledger; a calibrated prediction for a workload in `calibrated_from`; `held_out=true` for a workload that an earlier manifest of the same chip named as a calibration point.
- `settle` computes `held_out` itself (`calibration.computed_held_out`) and stores `declared and computed`. A declared `held_out=true` that settle cannot confirm fails check `workload_env` (decision: a false claim invalidates the record, it is not only relabeled). Also in `workload_env`: `history_cutoff_utc <= t_freeze_tsa`, and every `calibrated_from` run has a valid stamp earlier than `t_freeze_tsa` and a line for its workload.
- Deviation: the review's new checks sit inside the existing six checks (`workload_env`), not in a seventh check, because `test_happy_path_rented_chip` pins the exact list of six check names.
- "Earlier manifest" means the timestamp in its freeze_id (`calibration.earlier_calibration_points`). A manifest added later with an older name is review item P2-8 (not fixed).
- Freeze does not check `history_cutoff_utc` (settle does, against the TSA time). The `calibrated_from` runs are only checked for existence at freeze time; their stamps are checked at settle.
- Existing tests edited: none (`tests/ledger_support.py` `World.freeze` takes `calibrated_from`).

### P1-3: pc4090 only on the rtx4090
- Schema: `provider == "pc4090"` if and only if `chip == "rtx4090"` (`Measurement`). Settle: `order` fails for a rented provider on `rtx4090` and for `pc4090` on any other chip; the tier is forced to `T0` whenever the provider is `pc4090`. No deviation from the review.
- Existing tests edited: none.

### P1-6: rough_prior precondition fails closed
- `Prediction` refuses `predictor.tier == "rough_prior"` without `inputs.expected_instr_class`. Settle sets `precondition_violated` when the observed class is anything but `same` (so `unknown` counts). No deviation from the review.
- Existing test edited: `test_rough_prior_can_never_be_default` builds a rough_prior prediction, so its fixture now carries `expected_instr_class` (the tier checks it asserts are unchanged).

### P1-5: ledger commits with the repo's hooks
- `Ledger.commit` first calls `ensure_scan_config`: it writes `.pre-commit-config.yaml` (the same gitleaks 8.30.1 hook as `main`) into the ledger worktree if missing, and copies the repo's `.gitleaks.toml` (Modal and door-key rules). Both files are committed to the `ledger` branch with the first CLI commit, as the review proposed. This puts two dotfiles at the root of `ledger`, which v3 section 4.1 describes as holding only `ledger/**` and `reports/**`; the plan text needs a one-line edit (not done: plan files are out of scope).
- Deviation from the lead's alternatives: no scoped exception for `*.pem` in the main hook. The archive is `*.crt` (P0-1), so the `forbid-secret-files` hook is left unchanged and still applies on `main`. The ledger config has gitleaks only.
- `freeze()` now cleans up when the commit is refused (`Ledger.reset_worktree`: unstage, delete the files the freeze wrote), raises `FreezeError("... could not be committed ...")`, and a retry works.
- The new tests (`tests/test_review_p1_5_ledger_hooks.py`) install a real `pre-commit` hook in the temp repo and use real gitleaks. They skip when gitleaks 8.30.1 is not on PATH. S11 must install gitleaks 8.30.1 in CI, or the tests skip silently there.
- Existing tests edited: none.

## Build-phase exception: push to main (the owner, 17 Nov 2026)
- Rule from the owner: until v0.1 is finished, commit and push straight to `main`. No issues, no PRs, no approvals. `chip-sim-research/chipcast-build-plan.md` has the same decision.
- `.claude/hooks/guard.py` now allows a plain `git push` to `main` only while `git ls-remote --tags origin v0.1.0` prints nothing. When the tag exists, or when `ls-remote` fails (fail closed), push to `main` is blocked again. `CLAUDE.md` has a "Build phase" section and the "Never push to main" line now reads "once the tag v0.1.0 exists".
- Kept in every phase: `gh pr review`, `gh pr merge`, `gh api` with `/reviews` or `/merge`, `/approve` comments, `gh repo create --push`. Added in every phase: force pushes (`-f`, `--force*`, `+ref`), `--delete`, `--all`, `--mirror`.
- Tests: `tests/test_guard_hook.py` (new, 4 tests, uses a local bare repo as origin).
- `build/v0.1` was never created on origin; all work since S3 sits on `main`.

## S6: predictors and preconditions (17 Nov 2026)
Code: `src/chipcast/{workloads,cards}.py`, `src/chipcast/predictors/{base,intervals,preconditions,spec_roofline,wave_scaling,eff_transfer,records}.py`, `suites/v0.yaml` (generated, 56 workloads). Tests: `tests/test_predictors.py`, `tests/test_preconditions.py`, `tests/predictor_support.py` (synthetic round-number cards).
- Units: every measurement `value` is the median time of one call in ms (`metric.name = time_ms`), also for `copy`.
- Qwen3-8B `config.json` (728 bytes, 17 Nov 2026, sha256 `f7c4eadf...c30`): hidden 4096, intermediate 12288, 32 query heads, 8 KV heads, head_dim 128, vocab 151936. Suite v0 has 56 workloads (v2 said "about 60"): 3 copy, 23 gemm_bf16 (4 squares + 4 layer shapes x M in 1,16,128,2048 + lm_head x M in 16,128,2048), 18 gemm_fp8 (3 squares + 5 shapes x M in 16,128,2048), 5 decode_gemv (M=1), 6 attn_decode, 1 launch. 21 workload families.
- Deviation: M=1 projection shapes appear both as `gemm_bf16.1x...` (v2 text) and as `decode_gemv`. They are the same shapes; the two kinds stay because v2 lists both and the instruction-class table treats them differently (gemv class is unknown).
- Preconditions (v3 S6) are fail closed: a null card field, a missing trace, an empty grid or a missing source measurement fails the check it feeds, and the reason says "unknown input". Class table: (gemm, bf16|fp8) -> mma_sync (sm_89), wgmma (sm_90), tcgen05 (sm_100, sm_103); (copy, launch) -> none; gemv and attn_decode have no entry (class unknown, never in slice). The traced class ignores `none` helper kernels (memset, elementwise) in `preconditions.dominant_class`; settle still uses its own all-kernels rule (review P2-4, not fixed).
- UNVERIFIED numbers (not read from a source): the wave estimate assumes up to 2048 threads and 32 blocks per SM for every arch, ignoring registers and shared memory. It gives the smallest wave count, so check 2 errs toward "out of slice". `sm_103` as the B300 arch label is still a label (review P2-9).
- wave_scaling deviates from Habitat in three ways, listed in the file header: shape-based FLOPs/bytes, ratio of dense tensor peaks instead of clock x SM ratio (boost clocks are null on most cards), no small-kernel special case (a grid under 4 waves is `slice=out`). `resimplified_ms` is kept as an ablation function, not a registered predictor.
- wave_scaling and spec_roofline write a record outside the slice with `slice=out` and the failed checks; only `eff_transfer` abstains. A predictor also abstains when a card number is null (H200, B200, B300 have no SM count, so their records are always out of slice; wave_scaling still predicts where bandwidth and peak exist).
- eff_transfer: also abstains if the source efficiency is above 1 (the source ran faster than its spec roofline, so the spec is not a ceiling). Interval at least +-25%.
- Intervals: empirical P10-P90 of ln(measured/predicted) from 10 or more settled records older than the cutoff, else fixed +-25% (sm_89, sm_90 targets) or +-35% (sm_100, sm_103; unknown arch gets +-35%). The basis (`assumed` or `empirical`) is not stored in the prediction (a new optional field would change `pred_id` of old records, review P2-6).
- S6 predictors write `zero_shot` only. Calibrated predictions need the S13/S15 target sweeps.
- OPEN: abstentions are appended to `ledger/abstentions.jsonl` (hash-chained, `records.write_abstentions`) but are not in the stamped manifest. An author could abstain selectively after seeing results. They are a deterministic function of the frozen cards and the source measurements, so `replay.py` (S10) must recompute and compare. Putting them in the manifest needs an edit of `freeze.py` and `settle._load_predictions` (S3-S5 code), not done here. **CLOSED 17 Nov 2026** (see "Abstentions in the manifest" below); `replay.py` (S10) should still recompute them and compare.

## S7: bench kit (17 Nov 2026)
Code: `bench/{common,copy_bw,gemm,decode_gemv,attn_decode,launch,run_suite}.py`, tests `tests/test_bench.py` (27 tests, no torch, no GPU). The bench is standalone (needs `pyyaml` and torch only); it does not import `chipcast`. A test checks that its analytic model equals `chipcast.workloads.analytic` for all 56 workloads.
- Order per workload: 10 warm-up and 50 timed calls (CUDA events, one process run), THEN one untimed `torch.profiler` iteration for the kernel list. A test (fake torch) checks the order. Timed numbers never include profiler overhead.
- `run_suite.py --dry-run` prints one JSON line per workload with `kernels: []` (56 lines) and never imports torch (tested in a subprocess).
- Smoke gate (v2 S7): the 1 GiB copy under 70% of the card bandwidth, or the 8192 GEMM under 50% of the card's dense bf16 peak, sets `anomaly` on that line, stops the suite, exit code 3. Settle already fails `workload_env` for any line with `anomaly`.
- Skipped workloads (a torch without fp8 or `enable_gqa`, a chip that refuses `_scaled_mm`) print `SKIP {json}` on stderr and write no measurement line (settle needs a numeric value, and a skipped record must never be faked).
- Cold weights: GEMM B, GEMV W and the attention K/V rotate over a pool of copies (at least 512 MiB in total, at most 32 copies), so small shapes do not stay in L2. This choice is not stored in the measurement (the schema has no field for it). The same rule runs on every chip.
- The SDPA backend is not stored either; it shows in `kernels[].name` (`pytorch_flash::flash_fwd_*` on the 4090).
- `launch.empty`: 100 launches of a one-element add per call, value = time per launch.
- `EnvInfo` is filled from `nvidia-smi` (it refuses to invent a value for `[N/A]`) and torch. The arch list and backend flags go to stderr as `ENVINFO {json}` (the schema has no field for them). `clocks_locked` is always false.

### 4090 profiler probe (S7 "verify the trace carries grid/block")
- Preconditions: `health.py` printed `pc HEALTHY ... gpu: NVIDIA GeForce RTX 4090 0% busy, 0.4/24.0 GB`; no file in `~/cluster/reservations/` except the `ended` folder; no wsl.exe or ffmpeg.exe process; `nvidia-smi` 0%, 431 MiB (under 1.5 GB). One short WSL job, read-only use of `~/plan40-sglang/bin/python`, 4 workloads x (3 warm-up, 5 timed, 1 profiled call). Afterwards `nvidia-smi` read 0%, 431 MiB; the temporary folder `C:\cluster\chipcast-bench` was removed.
- Result: **the trace carries grid and block.** Examples: `ampere_bf16_s16816gemm_bf16_128x64_ldg8_f2f_stages_32x6_nn` grid [8,16,1] block [128,1,1] (classed mma_sync); `pytorch_flash::flash_fwd_splitkv_kernel` grid [1,8,8] block [128,1,1]; `internal::gemvx::kernel<...>` grid [256,1,1] block [16,4,1].
- Finding 1: the 64 MiB D2D `copy_` launches NO kernel (a copy-engine memcpy). `kernels` is `[]` for `copy.*`, so `preconditions` check 2 fails closed ("no traced kernels") and no copy workload can enter the `eff_transfer` slice. Accepted: v3 expects `eff_transfer` to abstain on most workloads. Not changed.
- Finding 2: `decode_gemv` runs a CUDA-core `gemvx` kernel (class `none`), not a tensor-core kernel. The class table for gemv stays "unknown" (library choice depends on shape).
- Finding 3 (for S8): the 4090 environment is torch **2.14.1+cu130**, CUDA 13.0, cuBLAS pip package `nvidia-cublas 13.1.1.3`, driver 617.42, PyYAML 6.0.3, arch list `['sm_75','sm_80','sm_86','sm_90','sm_100','sm_120']` (no `sm_103` for B300, no `sm_89` cubin: the 4090 runs the `sm_86` cubins). The Modal image must pin this torch. `nvidia-smi` accepts both `clocks_throttle_reasons.active` and `clocks_event_reasons.active`.
- Kernel-name patterns: the `sm89`-family (Ampere-style `s16816`), `gemvx` and flash names were seen in this trace. The `sm90_xmma_gemm`, `nvjet_sm90`, `nvjet_sm100` patterns are UNVERIFIED until the first Hopper/Blackwell run (S15). Unmatched names are `unknown` (fail closed).
- Not run: the full suite (it needs a freeze first: S13).

## S8: runners, Modal provider-time field, P1-1b (17 Nov 2026)
Code: `runners/{pc4090.sh,run_wsl.ps1,net_guard.ps1,modal_app.py}`, `src/chipcast/runner_gate.py`, `config/{chips,budget}.yaml`; `settle.py` and `witness.py` changed for P1-1b (below). Tests: `tests/test_runners.py` (11), `tests/test_s8_provider_binding.py` (5).

### Modal provider-time field (read-only, no app launched, no spend)
- Read on 17 Nov 2026 from the source of the installed `modal` client 1.6.2 (`modal/cli/app.py` `list_`, `modal/cli/utils.py` `_col_name_to_json_key`, `modal/_utils/time_utils.py`), plus one live call `modal app list --json`, which printed `[]` (no app exists, so the JSON of a real answer was NOT seen).
- With `--json` the keys are the snake_case of the table headers: **`app_id`, `description`, `state`, `tasks`, `created_at`, `stopped_at`**. The S4 guess "Created at" / "App ID" was the table-header spelling; the code accepts both. The time is `AppStats.created_at` from the Modal server, rendered by `isoformat(sep=" ", timespec="seconds")` with the zone offset of the machine that runs the CLI, for example `2026-11-17 22:40:03+03:00`. `fromisoformat` parses it (tested). Precision is 1 s, which is far below the 60 s skew rule.
- `description` is the name given to `modal.App(name)` (`app.py`: `description if not None else name`). So the app name is readable in the same answer.
- Retention after the app stops: NOT verified. The CLI says the list shows apps "running, deployed or recently stopped"; how long a stopped app stays listed is not documented, and checking it needs a real app (spend). Mitigation: `settle_run` fetches the record, stores it raw and stamps it, so run it right after the app stops. S15 must do that and confirm the field is still present at that point.
- The list is per Modal environment (`--env`); the default environment is used.
- GPU strings (https://modal.com/docs/guide/gpu, read 17 Nov 2026): `H100`, `H100!`, `H200`, `B200`, `B200+`, `B300`. Modal may upgrade `H100` to an H200 at the same price; `H100!` prevents it. `config/chips.yaml` uses `H100!`, and the container checks the device name too.

### P1-1 (b) closed as the review specified, with a residual
- The runner names the app `chipcast-<first 16 hex of the manifest sha256>` (`witness.app_name_for_manifest`). `settle` now fails check `order` unless the cited app's `description` carries that name (`witness.parse_provider_app_name`). A record whose app has no name, or another manifest's name, fails.
- Residual, stated plainly: this does not prove that the numbers came from that app. An author could still start an empty app with the right name after the freeze and run the real job elsewhere before it. Modal signs nothing (R13/R16 stay). What the binding adds: the cited job must be an app made for THIS manifest, so a leftover or unrelated job id cannot stand in. The in-container self-stamp (`tsa_stamp` before return) proves only that the file existed by then.
- Existing test file edited: `tests/ledger_support.py` (the fake `modal app list` entry now carries `description`, computed from the manifest). No assertion was changed or removed. All earlier tests pass.

### Runner decisions
- `modal_app.py --dry-run` contacts nothing (no image build, no Modal call). It prints the plan and `provider-time field it will read: created_at`. v2 wanted `modal run ... --dry-run` to build the image without a GPU; a build runs on Modal's servers and counts as spend, so it is not done. `--launch` is refused until the spend gate (S9) is wired, and always needs a verified `--freeze-id`.
- The Modal function body (`run_bench_in_container`) is NOT run anywhere (no spend). Tested: the gate, the preflight function and the plan. Untested: the image build, `add_local_dir`, `serialized=True` on dynamically made functions, the in-container `tsa_stamp` over Modal's network. S15 is the first real run.
- Image pins `torch==2.14.1+cu130` from `https://download.pytorch.org/whl/cu130` (same as the 4090's torch; a cp312 manylinux x86_64 wheel is listed there, 17 Nov 2026), `pyyaml==6.0.3`, `rfc3161-client==1.0.9`. `modal` itself is the uv tool on the Mac, not a project dependency. Open: `sm_103` (B300) is not in that torch's arch list, so B300 stays out of v0.1 (`chips.yaml` has no b300 route).
- `pc4090.sh`: gate first (`runner_gate check`: token verifies, manifest on `origin/ledger`, chip matches), then the hotspot guard, then copy (bench, suite, card: a few KB), then WSL with `~/plan40-sglang/bin/python` (read-only use, no install). `bash -n` passes; the SSH path was not run (it needs a freeze; S13).
- Prices in `config/chips.yaml` are the Modal page values copied from `pricing-notes/deals_gpu_rental.md` (read 17 Nov 2026): H100 3.95, H200 4.54, B200 6.25 USD per GPU-hour. B300 has no Modal price, so no route.

## S9: score, report, spend (17 Nov 2026)
Code: `src/chipcast/{score,report,spend}.py`; `runners/modal_app.py` now wires the spend gate. Tests: `tests/test_score.py` (16), `tests/test_spend.py` (11).
- Cell key: (tier, class, instr_match, slice, kind, predictor, transfer_mode). Every group is also built with kind = `all`; that is the headline view. Rank pairs form only inside one (chip, kind).
- MdAPE interval: cluster bootstrap over (chip, family) clusters (a family on two chips is two clusters), 2000 resamples, seed 20261117 printed in every report, 95% percentile interval. P90 = linear-interpolation quantile of abs error. Signed bias = median signed error (v2 says "signed bias" only; median matches MdAPE).
- Coverage and rank accuracy: 95% Wilson. Rank pairs are not independent; the Wilson interval treats them as if they were (it is optimistic). Equal predicted values count as a wrong order. Close calls (measured gap under 10%) are counted and excluded.
- INSUFFICIENT: `n < 30` or families `< 5` prints `INSUFFICIENT (n=12, families=3), do not trust` and carries no metric field in JSON; `headline_cells` drops it, drops `eff_transfer` and drops T0. B300 may use `n >= 20` only if the chip is passed in `supply_limited`; the cell is then labelled.
- Records not scored, and counted in the report: settlement not `ok`; `precondition_violated`; order not proven by the provider on a rented chip (`order_witness=self`; this is review P2-7, handled in S9 instead of a new Settlement field); `calibrated` but not `held_out`.
- `instr_match` in a cell is the prediction's frozen value (static table at freeze time), not the observed one. The observed class only drives `precondition_violated`.
- Bars (v2 section 5.5) are computed for headline-style cells (class transferable, kind all): T1 zero-shot 20%, calibrated 10%; T2 25% and 15%; coverage band 70-90%; rank accuracy 80% on at least 30 pairs. `pass (fragile)` when the interval crosses the bar. No cell exists yet, so nothing has been judged.
- Spend: `check` refuses a rented launch without a `question` of at least 20 characters (the length is my choice; the text itself is not judged), an estimate over the per-run cap, day or month cap overruns, Modal total over the v0.1 cap ($5), and spend reaching 80% of the month cap without `owner_ok`. The owner's yes never lifts the month cap. `authorize` appends the run to `ledger/runs.jsonl` with `max_end_utc = start + timeout + 15 min`. Open runs count at their estimate until `record_spend` closes them. Modal spend is recorded as the estimate; the Modal bill is the truth (R16).
- `modal_app.py --launch`: freeze gate, then `spend.check`, then stops unless `--yes-spend`. The launch body is NOT run against Modal (no spend in S6-S9). `modal` is not a project dependency; S15 decides how to run it.
- Not done: the monthly "spent vs needed" report (v3 section 5.4) and a `chipcast score|report|spend` CLI. `report.write_report(led, name, title)` writes `reports/<name>.md` and `.json` into the ledger worktree; committing them is the caller's job (S13).

## S3-S5 re-review fixes (17 Nov 2026)
Source: `chip-sim-research/review-S3-S5.md`, section "Re-review". Lead scope: N1, N2 (zero_shot included), leaf-pin set, abstentions in the manifest, P2-4.

### N1: manifests are ordered by TSA time (17 Nov 2026)
- `calibration.earlier_manifests` verifies each manifest's RFC 3161 token and orders by genTime. File names never decide the order. A manifest whose token does not verify counts as earlier (safe side: it only removes held-out status).
- `freeze_id` time must be within 300 s of the verified TSA genTime. Freeze checks it right after stamping and refuses (files cleaned up). Settle fails `manifest_tsa` with the same rule.
- The held-out refusal in freeze now runs after the stamp, because "earlier" needs the TSA time. Cost: a refused freeze may spend one TSA call.
- Test: `tests/test_review_n1_tsa_order.py` (4).

### N2: a measured workload is never held out (17 Nov 2026)
- `calibration.measured_before(chip, t_freeze)`: workloads with a line in a measurement file of that chip whose token time is at or before `t_freeze_tsa`. A file whose token does not verify counts as seen (safe side).
- Settle: `held_out = claimed and not calibrated-from/earlier-point and not seen_before`, for every `transfer_mode` (lead decision: zero_shot too). A zero_shot record stays valid (`ok` unchanged) and is labeled `held_out=false`. A calibrated record that claims `held_out=true` for a seen workload fails `workload_env`.
- `calibrated_from` may name only workloads that manifests of the same chip, stamped earlier, listed as `calibration_points`. Freeze refuses it; settle adds it to `workload_env`. A calibrated prediction with `held_out=true` for a workload already measured is refused at freeze.
- Consequence (reviewer's "least confident", decided by the lead as a hard rule): every repeated suite session labels its zero_shot records `held_out=false`. No new schema field.
- Existing tests: setups of `test_review_p1_2_calibration.py` changed, no assertion touched. Three tests now name the workload as a calibration point of freeze A (the new rule). `test_settle_computes_held_out_itself` also bypasses the two new freeze guards (`calibrated_from_problems`, `measured_before`), as it already bypassed the old one.
- Test: `tests/test_review_n2_seen_before.py` (5).

### N3: leaf-subject pin is an append-only set (17 Nov 2026)
- `TsaTrust.leaf_subject: str` became `leaf_subjects: frozenset[str]` (a bare string is still accepted and coerced; an empty set is refused). `tsa_verify` accepts a token if it verifies under any pinned subject. Today the set has one entry, `CN=sigstore-tsa,O=sigstore.dev`. On a rotation: ADD the new subject, never remove an old one, so manifests and measurements stamped earlier keep verifying.
- `tests/test_review_n3_leaf_pin.py::test_production_pin_is_append_only` holds a list of every subject ever pinned and fails if one is missing from `SIGSTORE_TRUST`. Append to that list on each rotation.
- Existing test edits (no assertion weakened): `test_the_pin_is_in_code...` now asserts `leaf_subjects == {"CN=sigstore-tsa,O=sigstore.dev"}` (was `leaf_subject ==` the same string); `tests/tsa_fake.py::trust_of` pins the subjects of all given TSAs (was only the first).
- Added the review's missing test: pinned root present, token signed by another key with the same leaf subject (4 chain variants: evil leaf + evil root, evil leaf only, pinned root only, forged CA issued in the pinned root's name). All refused; the honest token verifies against the same pin.
- Not done (N4, P2, out of scope): a gate line against `trust=` in production code (S10). The review's advice to run the `network` smoke test before each rented session stays an S8/S15 preflight item.

### Abstentions in the manifest (17 Nov 2026)
- `Manifest.abstentions: list[{workload_id, predictor, failed_checks}]`, additive (default empty; older manifests still load; new manifests carry `"abstentions":[...]`, so their bytes and hash differ from the pre-change form). Sorted by (predictor, workload_id), failed checks sorted. The RFC 3161 token covers it.
- `freeze(..., abstentions=[Abstention])`: refuses a wrong chip, a duplicate, and a predictor that both predicts and abstains on one workload.
- `records.write_abstentions` raises `AbstentionError` and writes nothing unless every abstention is listed in the stamped manifest of that freeze (same predictor, workload, failed checks).
- Settle: any row in `abstentions.jsonl` for the freeze that the manifest does not list fails check 1 (`prediction_hashes`) for every record of that freeze (new module `abstentions.py`). Reason for check 1: it is the check about the frozen content. No new check name, so score and report code (S9) are untouched.
- Not enforced: a manifest-listed abstention that is missing from the jsonl (hides an abstention from the report count). `replay.py` (S10) should recompute and compare.
- Existing test edit: `test_write_abstentions_appends_to_the_chained_file` now freezes first (a manifest must exist); its two assertions are unchanged. `tests/ledger_support.py::World.freeze` gained an `abstentions` pass-through.
- Test: `tests/test_review_abstentions.py` (6).

### P2-4: `none` helper kernels (17 Nov 2026)
- Small, so fixed. `settle.observed_instr_match` ignores kernels of class `none` when at least one compute kernel exists. If every kernel is `none` they are compared as they are (the 4090's `gemvx` is really `none`). `unknown` still wins. Test: `tests/test_review_p2_4_helper_kernels.py` (4).
- Left open from the same review (not in scope): P2-8 only for ordering (closed by N1); N4 (`trust=` gate line, S10).

## Review S9 fixes (17 Nov 2026; review: `chip-sim-research/review-S9.md`)
Every item has a regression test in `tests/test_review_s9_*.py`. No existing test was edited. P2 items stay open.

### P0-1: one record per prediction (the reviewer's proposal, logged as the rule)
- `score.split_eligible` scores the first eligible settlement of each `pred_id` in ledger order. Later eligible ones are counted under "repeat measurement of an already-scored prediction" in "Excluded records". An invalid (`ok=false`) first settlement does not hide a later valid one.
- Repeat runs of one freeze (a re-run after a crash, a second provider, a variance run) belong in the provider-variance table (v3 §7 week 5-8), never in n. v3 itself did not say how repeats count; this is the rule now.

### P1-2 to P1-4 (scoring and report)
- `headline_cells` keeps only class `transferable`. Tier tables have a `class` column; the rough-prior table has a `tier` column.
- A record with `held_out=false` is excluded in every mode ("not held out (chip+workload measured before the freeze)"), except T0 (the own machine measures the same workloads on purpose). The calibrated-not-held-out reason text is unchanged. This follows lead decision N2 and is live now: settle keeps `ok=true` and sets `held_out=false` for a repeated zero-shot workload.

### P1-5: spend gate fails closed
- Free only when `route.provider in OWN_PROVIDERS = {"pc4090"}`. Any other string is rented, whatever its spelling. `load_routes` rejects a provider outside `OWN_PROVIDERS | RENTED_PROVIDERS` (modal, runpod, vast, lambda, lium, hyperstack, jarvislabs) and a rented provider with price 0.
- Deviation (conservative): the v0.1 $5 cap, approved by the owner for Modal, now counts every rented provider together (it summed Modal only before). No other rented provider is approved in v0.1.

### P1-6: one timeout, and the estimate is a reservation
- `runner_gate.validate_timeout`: `0 < timeout_s <= 1200`. `launch` passes the same value to `spend.check` and to `build_app(timeout_s=...)`, so the Modal function timeout equals the estimated timeout (a launch with `--timeout-s 60` can no longer run 1200 s).
- `launch` no longer books the estimate as spend. The run stays open in `runs.jsonl` and counts at its estimate (an upper bound on the GPU price). `modal_app.py --close-run RUN_ID --billed-usd X` books the real bill by hand. Not exercised against Modal (no spend in the build).
- Still open (P2-12): the estimate covers the GPU price only; compare with the real bill in S15.

### P1-7: statistics tests
- `tests/test_review_s9_p1_7_statistics.py` (6 tests): the cluster interval equals the hand-enumerated 6^6 interval [7.5, 27.5] (a record-level bootstrap gives [12.5, 22.5]); mixed-sign fixture with bias -5.5 against an abs-error median of 7.5; under- and over-prediction signs; `2000 resamples` in the basis, the header and the JSON.
- Mutation check (probe `mutate.py`, new file as target): record-level bootstrap, bias from abs error, flipped bias sign, 200 resamples: all four FAIL (caught). Before: all passed.

## S10: gates (17 Nov 2026)
Code: `gates/` (`_common.py`, `protected_paths.txt`, `check_protected.py`, `check_sources.py`, `check_no_secrets.py`, `check_trust_pin.py`, `check_diff_budget.py`, `check_attribution.py`, `check_approval.py`, `check_ledger.py`, `replay.py`, `acceptance.py`, `run_gates.py`), `src/chipcast/version.py`, `Makefile`. Tests: `tests/test_gate_*.py`, `tests/test_version.py`, `tests/gate_support.py` (about 100 tests; they build throwaway git repos and a fake-TSA ledger). `pyproject.toml` got `pythonpath = ["gates"]` for pytest so tests import the gate scripts by file name.

### S10 build-phase behavior (explicit, not silent)
- Every gate is strict by default. `make gate` on a commit that edits a protected path FAILS.
- `--build-phase` (used by `make gate-build` and by `gate.yml` on push to main only) turns protected-path findings and diff-budget findings into `ALLOWED (build phase)` lines, only while `git ls-remote --tags origin v0.1.0` succeeds and prints nothing. Tag present, or origin unreachable: the flag does nothing (fail closed).
- Attribution, secrets, trust-pin, sources, replay and the approval check have no build-phase relief.
- `gate.yml` on `pull_request` never passes the flag, so the throwaway PR is judged strictly.
- Why not "off during the build": a silent off would also hide a real violation. With the flag, each edit is listed in the log.

### Protected paths and append-only files
- `protected_paths.txt` has three sections: `[protected]`, `[new-files-allowed]` (`tests/`: a new test file is the way to change tests), `[append-only]` (`NOTICE`, `UPSTREAMS.md`, `research/sources.jsonl`, `CHANGELOG.md`). Modification, deletion or rename of a protected path fails. A NEW file under a protected path fails too, except under `tests/` (v2 said "modification or deletion"; a new file in `gates/` or `.github/` is just as dangerous).
- The list is read from the MERGE BASE, so a change that deletes a line from the list is judged by the old list.
- Append-only: the base bytes must be a prefix of the new bytes; deletion fails.
- Deviations (conservative; the lead may veto): added `Makefile` and `.claude/hooks/` to `[protected]`. Without them an agent could switch `make gate` or the guard hook off through files that are not listed. `uv.lock` does not count in the diff budget (generated).

### Other gates
- `check_no_secrets`: gitleaks 8.30.1 on `merge-base..HEAD` (`--history`: whole history, used in CI); tracked files matching secret names or ignored by `.gitignore` (`git ls-files -ci`); content scan of tracked text files for Modal ids and secrets, the LiteLLM `sk-` shape, GitHub prefixes (`ghp_ gho_ ghs_ ghu_ ghr_ github_pat_`) and private key blocks. A missing or other gitleaks fails. Values are never printed.
- `check_trust_pin` (N4, closed): an AST scan of `src/`, `runners/`, `bench/`. `trust=` and `tsa_trust=` may only forward `led.tsa_trust`, `self.tsa_trust` or a parameter of the same name.
- `check_sources`: while `UPSTREAMS.md` does not exist (until S12) the dependency, "Adapted from" and license rules are SKIPPED with a visible note. Once it exists they are enforced (rows for every dependency and header, NOTICE names the upstream, allowlist MIT/Apache-2.0/BSD-2/BSD-3, `idea-only` rows exempt, `ots` only as role `tool`, never in `pyproject.toml`). `research/sources.jsonl` rules pass while the file is absent or empty (until S14). Non-empty: canonical lines via `schema.parse_sources_text`, byte prefix of the base, no duplicate (id, status), and `scripts/render_sources_view.py` (S14 must write it; prints the view to stdout) must reproduce `research/SOURCES.view.md`.
- `check_attribution`: author and committer must be `modimorph <101812544+modimorph@users.noreply.github.com>`; no `claude` or `anthropic` anywhere in a commit's author, committer or message. One exception: committer `GitHub <noreply@github.com>` when the AUTHOR is modimorph (what GitHub writes on a web-UI squash merge).
- `check_approval`: comment by the exact login `modimorph`, body exactly `/approve <40-hex head sha>` (whitespace around it is ignored). Another sha, a short sha, extra words or another login fail.
- `check_diff_budget`: 400 changed lines outside `research/` and `uv.lock`; at most 1 new runtime dependency.
- `check_ledger` (not in `make gate`; runs in `ledger.yml`): hash chains; prefix property against `--prev`; every manifest validates, file hashes match, token verifies against the pinned root; every measurement token verifies; every settlement is re-derived from the stored files (error values, interval hit, `t_freeze_tsa`, `t_end_tsa`, provider start time and `provider_raw_sha256`, `ok` equals the AND of its checks). The previous open item is closed here: for a freeze that has a settlement, every abstention its manifest lists must be a row in `abstentions.jsonl`, and no row may name one the manifest lacks. Before the first settlement a missing row is allowed (the row may still be on its way). `prev_manifest_sha256` is checked in freeze_id order, as `freeze._previous_manifest_sha` writes it (bookkeeping only).
- `replay`: head and base code (the base tree comes from `git archive` of the merge base) re-predict every `ok` settlement with the tree's own workloads, cards and predictor, with `log_errors=()` and the 4090 observation from the ledger. Fails on any predictor exception, or when the reference predictor's MdAPE rises more than 0.5 pp in any chip tier. Reference = frozen tier `default` if any exists, else `baseline` (`spec_roofline`). Limit: freeze-time history and error bands are not replayed, so only point predictions are compared. Passes vacuously while the ledger has no settlement.
- `acceptance.py`: criteria from the diff only (cards, predictors, sources, adapted code, version and CHANGELOG, secrets). A card value change needs two distinct URLs across `source` and `note` (the schema has one `source` field, so the second goes into `note`), measured fields change only with a `ledger/measurements/` reference, and with `--online` each page must contain the value and a unit (`pdftotext` for PDFs). Offline those criteria show `manual`. The "id equals the dedupe key" criterion is `manual` until `dedupe.py` exists (S14). Version and CHANGELOG criteria are `skipped` until the tag v0.1.0 exists (the build has no version history); after that a mismatch with `version.py`'s computed bump fails.
- `version.py`: the bump table of v3 6.5 as code (path classes plus added and removed lines for schema `/v2` strings and `tier = "default"` changes); pre-1.0 turns MAJOR into MINOR; `changelog_entry` renders Added/Changed/Fixed, Sources and Scores. An edited predictor counts as MINOR unless the caller passes `replay_flat=True`.

### Still open after S10
- `UPSTREAMS.md`, `NOTICE` rows (S12) and the sources view renderer (S14) do not exist; their rules are skipped as logged above.
- The settle re-check in `check_ledger` re-derives the recorded facts. It does not re-run the six settle checks end to end (that needs the author-side git state and the network).
- P1-5 tests (`test_review_p1_5_ledger_hooks.py`) and the gate tests need gitleaks 8.30.1 on PATH; CI installs it with a checksum (S11).

## S11: CI (17 Nov 2026)
Workflows in `.github/workflows/`: `gate.yml`, `acceptance.yml`, `approval.yml`, `ledger.yml`, `release.yml`; shared setup in `.github/actions/setup-chipcast/action.yml`. No workflow uses a provider secret. The only token is the default `GITHUB_TOKEN`, with the least permission each job needs (gate and ledger: `contents: read`; acceptance: `pull-requests: write`; approval: `statuses: write`; release: `contents: write`, for the tag).
- Versions looked up on 17 Nov 2026 with `gh api`: `actions/checkout` v7.0.1 (released 2026-07-20, pinned by commit `3d3c42e`), `astral-sh/setup-uv` v10.3.3 (2026-10-28, pinned by commit `68559e9`), uv 0.11.16 (the version of `uv.lock`'s toolchain on the Mac), gitleaks v8.30.1 (2026-03-21) with the sha256 of `gitleaks_8.30.1_linux_x64.tar.gz` from the release's checksums file (`551f6fc8...470eb`), checked with `sha256sum -c` before install. All are older than 14 days.
- `gate.yml`: `pull_request` (any base) and `push` to `main`. It checks out the PR head commit, not the merge commit. On a PR it runs `make gate BASE=origin/<base> GATE_FLAGS=--history` (strict: no build-phase relief). On a push to main it runs `make gate BASE=<before sha> GATE_FLAGS="--history --build-phase"` (S10 build-phase rule; no effect once `v0.1.0` exists). The job is named `gate`, so the check context is `gate`.
- `acceptance.yml` (job `acceptance`): runs `gates/acceptance.py --online`, posts one PR comment whose first line is `<!-- chipcast-acceptance diff_sha256=... -->`, updates the comment with the same fingerprint, and adds a new comment for a new diff (old ones stay). It fails when a mechanical criterion fails.
- `approval.yml`: on `issue_comment` and `pull_request`; always runs the default branch's `gates/check_approval.py` (never PR code); posts the commit status `approval` on the PR head SHA: `success` when valid, `pending` ("waiting for /approve") otherwise. Not exercised with a real `/approve` (agents never post it).
- `ledger.yml`: on push to `ledger`, checks out `ledger` and `main`, runs main's `check_ledger.py --root <ledger checkout> --prev <before sha>`. Exercised only when a push to `ledger` happens (the S13 loop); until then it has not run.
- `release.yml` + `gates/release_check.py` (tests: `tests/test_gate_release.py`): v3 says "creates the tag, fails if it exists" and "checks the CHANGELOG heading". Taken literally, every build-phase push to main (version 0.1.0, no CHANGELOG) would fail or tag by accident. Rules now: tag exists and the version did not change: noop; tag exists and the push changed the version to it: fail; no tag and a `## <version>` heading: create (S17's merge adds `## 0.1.0`, which creates `v0.1.0`); no tag, no heading, version changed: fail; no tag, no heading, version unchanged: noop (build phase). The tag is lightweight and made by the workflow's `GITHUB_TOKEN`.
- Not done: branch protection with required checks `gate`, `acceptance`, `approval` (the S1 probe settled what the plan allows; the build pushes straight to main until `v0.1.0`).

### S11 check record (17 Nov 2026)
- First `gate.yml` run (commit 2e70b4e) failed at 0 s: two step names held `: ` and the YAML did not parse. One fix (quoted names, plus `tests/test_workflows.py`), then the run on the push to main (run 44173298864) was green: 466 passed, 7 of 7 gates, build-phase relief logged.
- Throwaway draft PR #1 "ci check, do not merge" (one docs file), `gh pr checks`:
  - `acceptance  pass  20s`
  - `gate  pass  57s`
  - `post-approval-status  pass  10s`
  - `approval  pending  waiting for /approve 63715e4e7b from modimorph` (expected: nobody approved; the commit status works)
- The acceptance comment was posted by `github-actions` with the fingerprint line (`diff_sha256=88892de9...`); the version criterion read `skipped` (tag v0.1.0 absent). PR #1 was closed unmerged and its branch deleted.
- `ledger.yml` and `release.yml`'s tag step were not exercised: no push to `ledger` happened, and `release_check` answered `noop` on every build push (release run green). The first real tag is `v0.1.0` at S17.

## S12: UPSTREAMS.md and NOTICE (17 Nov 2026)
Files: `UPSTREAMS.md` (29 rows, the v2 section 4.6 columns, v2 initial rows plus the v3 section 4.6 rows), `NOTICE`, test `tests/test_upstreams_real_tree.py` (9 tests: versions equal `uv.lock`, runner and workflow pins equal their rows, every header names a commit equal to its row, ots is role `tool`, upstream copyright lines in NOTICE).

### Licenses and pins, checked at the pinned ref (`gh api repos/<r>/license?ref=<ref>`, PyPI JSON of the exact version), not copied from the plan
- Differences from the plan: pydantic is **2.14.2** (plan said 2.14.3), ruff **0.17.3** (plan 0.17.5), the Modal client is **1.6.2** (plan 1.6.4; it is a `uv tool` on the Mac, not a dependency), torch **2.14.1** (the 4090's torch; the PyPI license expression is a composite, the project LICENSE is BSD-3-Clause), checkout is v7.0.1 and setup-uv v10.3.3 (from the workflows). Licenses all matched the plan.
- `maxxfuu/Ridgeline` has no LICENSE file at `90dea3b0178f`; `karpathy/autoresearch` has none at `228791fb499a` (its README says MIT). Both are `idea-only`, license "none: idea only".
- **Correction of S2:** `geoffxy/habitat` HAS a `NOTICE` file (four copyright lines). S2 wrote that none exists. Apache-2.0 section 4(d) requires carrying it, so `NOTICE` copies it unchanged. The S2 note also had one transposed character in the LICENSE blob id; both are fixed in `docs/upstream-reading.md`.
- The `plan40` files are local code with no git commit. The "Adapted from" headers (and the rows) use the file's sha256 as the pin: `Adapted from plan40/harness/<file>@<sha256>`. The gate regex takes the first 40 hex characters; the headers carry all 64. `runners/net_guard.ps1` was an unchanged copy without a header; it has one now (one added comment line).
- `rapidfuzz` is declared but nothing imports it yet (S14 `dedupe.py`). The row says so.
- StasBekman table: role is `idea-only (data ...)`. A role `data` row would need an allowlisted license, and a cited fact table has none. No gate change for this.
- `ots` appears once, role `tool`, license LGPL-3.0-or-later (verified on PyPI and in the upstream LICENSE header).

### Build-phase relief used (protected path `gates/check_sources.py`)
- The UPSTREAMS rules switch on when the file exists, and it does now. Turning them on exposed one defect: `check_sources.py` scanned itself, and its docstring, regex and messages contain "Adapted from", so the gate flagged itself 12 times. Fix: `HEADER_SCAN_SKIP = {"gates/check_sources.py"}` (one exact file; every other file is still scanned) and an updated docstring. No rule was weakened; the new test `test_the_gate_does_not_flag_its_own_adapted_from_text` covers it.
- I did NOT turn "UPSTREAMS.md absent" into a failure. The existing test `test_without_upstreams_md_the_rules_are_skipped_loudly` asserts the skip, and CLAUDE.md forbids editing existing tests. Deleting the file is caught by the append-only gate instead, and the new test `test_upstreams_and_notice_exist_in_the_tree` fails if it is missing. Lead may veto: the alternative is a new gate branch plus a test edit.
- This commit edits `gates/check_sources.py` (protected). It passes `make gate-build` (the `ALLOWED (build phase)` line is logged) and the strict `make gate` after the push, when the diff against `origin/main` is empty.

## S14: sources move to JSONL (18 Nov 2026, straight to `main`, no PR: build phase)
Files: `research/archive/FINAL-SOURCES-2026-11-17.md`, `research/sources.jsonl` (150 lines), `research/SOURCES.view.md`, `scripts/convert_sources.py` (one-time), `scripts/render_sources_view.py`, `.claude/skills/chipcast-reinforce/scripts/dedupe.py` (key function and `--self-test` only; the rest of the skill is S16), `tests/test_sources_s14.py` (11 tests).
- Archive sha256 `7322dc17e080...6aa67` equals the original before the "Superseded" line was added (the test pins it). Line added to `chip-sim-research/FINAL-SOURCES.md` after the copy.
- Seed lines: `status: seed`, `added_date: 2026-11-17`, `source_run: seed-2026-11-17`, `id` = `dedupe.key(link)`. File order = old table order (score descending).
- Counts: 150 lines; 150 distinct links, each once; 0 exact-key duplicates; 0 summaries contained a `|` (the converter and renderer handle `\|` and a test covers it, but no real row needed it).
- Id kinds in the seed: arxiv, gh (one with a sub-tool path from `/tree/`, one from `/blob/`), x, url (hash). The wayback link (rightnowai) unwraps to the original URL before hashing.
- Key rules chosen where v2 left room (ids are stored forever, so these are now frozen; golden vectors in `dedupe.py --self-test`): owner and repo are lowercased; `/tree/<ref>/<path>` and `/blob/<ref>/<path>` keep `<path>` as the sub-tool and drop the ref (a doc file in a repo does not make the repo itself a duplicate); every other GitHub tail is dropped; the ref is one path segment; url keys use `https://host/path` with query, fragment, trailing slash and default port removed and `www.` kept. The v2 "normalized title" key is not part of the id and is left to S16.
- `same_idea_pairs`: 61 candidate pairs from `dedupe.py --self-test` (rapidfuzz `token_set_ratio` of summaries >= 55, or a repo name found in the other row's summary). Nothing deleted. These are candidates only; the Sonnet same-idea judge (S16) decides. Clusters I judged to be one artifact in several forms, by reading the summaries (not by the judge): Charon (`url:8f5ce9459083`, `url:13546e24bf37`); GPU Forecasters (`arxiv:2605.31464`, `gh:codezakh/gpu-forecasters`, `x:2061848168610881705`, `x:2061980435731890248`); HuggingArch (`gh:shenh10/huggingarch`, `x:2118961906761580781`, `url:7aa442c90ce0`); LLMServingSim (`arxiv:2408.05499`, `arxiv:2511.07229`, `arxiv:2602.23036`, `gh:casys-kaist/llmservingsim`, `gh:anon-iiswc24/llmservingsim`); paper and repo pairs for NeuSight (`arxiv:2407.13853`, `gh:sitar-lab/neusight`), TokenSim (`arxiv:2503.08415`, `gh:pku-lemonade/tokensim`), Phantora (`arxiv:2505.01616`, `gh:qdelta/phantora`), CudaForge (`arxiv:2511.01884`, `gh:optimai-lab/cudaforge`), LLMCompass (`url:d3c4a5ea4cd1`, `gh:princetonuniversity/llmcompass`), VibeCodeHPC (`arxiv:2510.00031`, `gh:katagiri-hoshino-lab/vibecodehpc`), SOL-ExecBench (`arxiv:2603.19173`, `gh:nvidia/sol-execbench`, `x:2110428372585394651`), ForeSight (`arxiv:2611.13762`, `x:2120554154167091261`); X posts about Accel-Sim 2.0 and `gh:accel-sim/accel-sim-framework` (`x:2097836205131886970`, `x:2097836199960305813`, `x:1910501210378870984`). Unsure: Frontier (`arxiv:2508.03148`, `arxiv:2605.21312`, `gh:netx-lab/frontier`).
- Old line 5 ("Built 2026-11-17 from  + ."): the input file names are missing and cannot be recovered from the file, so the view header says so and does not guess. The archive stays byte-identical.
- **C3 (v3): the owner has not answered.** No `status: adopted` lines were added. Habitat 2021 and the other v0.1 upstreams that are not among the 150 stay in `UPSTREAMS.md` only. Add them as `adopted` lines when the owner accepts C3.
- `check_sources.py` was not edited. Its jsonl rules pass while the file is absent (an existing test asserts that, and tests may not be edited); they now really run because the file exists: the gate prints `research/sources.jsonl: 150 lines` and compares the view with a fresh render. Deleting the file fails the append-only rule, and `test_sources_file_matches_the_archive` fails on any change to the seed lines.
- Build-phase relief used: the new `.claude/skills/chipcast-reinforce/scripts/dedupe.py` is under a protected path, so the commit was checked with `make gate-build` (the `ALLOWED (build phase)` line is logged). `research/sources.jsonl` is append-only; a new file has no old bytes to keep as a prefix, so no relief was needed for it.
- `make gate-build` on the S14 tree: 487 tests passed, 7 of 7 gates. The diff budget counted 560 changed lines outside `research/` (the budget is 400; the code and tests are about 400 and the DECISIONS text the rest), logged as `ALLOWED (build phase)`.

## Attribution gate narrowed; S12 review fixes (18 Nov 2026, straight to `main`, no PR: build phase)
Files: `gates/check_attribution.py`, `gates/check_sources.py`, `scripts/commit-msg.sh` (new, source of the hook), `CLAUDE.md`, `UPSTREAMS.md` (top text), `NOTICE` (top lines), `tests/test_attribution_narrowed.py` and `tests/test_review_s12_upstreams_rules.py` (new), two small edits to existing tests (below).
- **Why (A).** The CI `gate` run on cc1f15b failed: `check_attribution` matched the bare word in the path `.claude/skills/...` in a commit body. The owner delegated the call to the lead; the lead chose to match only real attribution (plan decision of 18 Nov 2026).
- **Now fails:** a `Co-Authored-By:` trailer line naming Claude or Anthropic, any `@anthropic.com` address, "Generated with Claude" / "Generated with [Claude Code", a `claude.ai/` or `claude.com/` link, any author or committer other than modimorph (the GitHub web committer stays accepted only for a modimorph author). **Now passes:** the words "Claude" and "Anthropic", and paths such as `.claude/hooks/guard.py`.
- Build-phase relief used: `gates/` is protected, so the commit was checked with `make gate-build` (the `ALLOWED (build phase)` line is logged). This is a precision fix: the author and committer checks are unchanged. The owner authorized this protected-path edit through the lead.
- The `commit-msg` hook strips the same forms. The hook is in `.git/hooks` (untracked), so its source is now `scripts/commit-msg.sh`; install with `cp scripts/commit-msg.sh .git/hooks/commit-msg`.
- **Existing test edits (two, both forced by the decisions).** `tests/test_gate_small.py`: the case "fix with ANTHROPIC help" must fail was removed (it is the bare word the decision allows) and the test was renamed; the other three cases are unchanged. `tests/test_upstreams_real_tree.py`: `row_for` returns the last row per name (the lead's P1-2 edit).
- **S12 P1-1.** An "Adapted from" header must match exactly one `UPSTREAMS.md` row by exact name, role starting `adapted code`, an allowlisted license (no idea-only skip), and a pinned cell holding the same commit (one hex string is a prefix of the other, at least 7 characters; the existing fixture has a short pin and a full header). The header regex reads up to 64 hex characters (P2-9 for free). Role keywords match only at the start (`idea-only`, `adapted code`, `tool`).
- **S12 P1-2.** `UPSTREAMS.md` is event-style: the last row per name wins for every rule. A bump after the tag is a new appended row.
- **P2s.** NOTICE lines 1-6 (the S1 placeholder) removed. The ots exemption needs the exact name `opentimestamps-client`, role `tool` and license `LGPL-3.0-or-later`; no other name is exempt. A row with the wrong cell count, an empty Name/Role/Pinned/License cell, or a `|` line outside a recognized table is an error.
- **Not done (reviewer's other P2s, outside the lead's list):** scan-set widening (P2-3), `crit_adapted` noise (P2-4), `HEADER_SCAN_SKIP` anchoring (P2-5), NOTICE in the wheel (P2-8), the modal row (P2-12), test-content hardening (P2-11).

## S13: first 4090 loop, glue code (18 Nov 2026, straight to `main`, no PR: build phase)
- Finding: S6-S9 built the parts but no command ran them (`cli.py` had only `card lint`; the Makefile has no `predict`/`freeze`/`settle` targets). Added `src/chipcast/loop.py` and the subcommands `chipcast predict|freeze|store-run|settle|report` and `card update` in `cli.py` (new code, tests in `tests/test_loop.py`, 6 tests). The Makefile is protected, so no make targets were added; the commands are `uv run --frozen python -m chipcast.cli ...`.
- `freeze` refuses a dirty tree or a HEAD that is not on `origin/main`; the predictor `version` is the 12-hex HEAD. Predictors: only `spec_roofline` (the other two need a source measurement on another chip).
- Abstentions (`launch.empty`: no FLOPs, no bytes) are listed in the stamped manifest, then written to `ledger/abstentions.jsonl` in a second ledger commit.
- `store-run` stamps the exact bytes of the measurement file (RFC 3161, fatal if it fails; OTS, not fatal) and stores `.jsonl`, `.tsr`, `.ots`.
- `card update` sets bandwidth and the dense bf16/fp8 peaks to the best achieved number (copy.* for bandwidth, `*.square` GEMMs for peaks), `provenance: measured`, source = ledger path@commit; the spec value and its source move into the field's `note`.
- `loop.py` has no `subprocess` import: an existing gate test allows only `witness.py` and `ledger.py` to touch it, so git runs through `Ledger._git`.
- Build-phase relief used: `make gate-build` (diff budget 538 > 400 lines; `check_diff_budget` ALLOWED line). No protected path edited.

### S13 bugs found on the first real run (18 Nov 2026), each with a regression test
- `runners/pc4090.sh`: the Windows command-line parser reads `\"` as an escaped quote, so `... C:\cluster\chipcast\bench\"` inside `powershell -Command "..."` gave "The string is missing the terminator" and the run stopped at the copy step (exit 98, before any GPU work). Fixed by dropping the trailing backslash (`Move-Item` into an existing directory works). Test: `tests/test_review_s13_ssh_quoting.py`. This was the "SSH path untested" risk named in S8.
- `ledger.yml` never ran on a ledger push: a push trigger reads the workflow file of the pushed branch, and the orphan `ledger` branch had none (S11 only exercised `gate` on main). `Ledger.ensure_scan_config` (same place that already copies `.gitleaks.toml`) now copies `.github/workflows/ledger.yml` from main into the ledger worktree when it is absent, never overwriting. The file is only the trigger: it checks out `main` and runs main's `check_ledger.py`. Residual: someone who can push to `ledger` can also edit this file; that is the same trust as the ledger itself (R13). Test: `tests/test_review_s13_ledger_workflow.py`.
- Protected-path relief used (build phase): `src/chipcast/ledger.py`. Both tests are new files.

### S13 run record (18 Nov 2026)
- Freeze `v0.rtx4090.20261117T214513`: 55 predictions (spec_roofline, zero_shot), 1 abstention (`launch.empty`, listed in the manifest). TSA genTime 2026-11-17T21:45:13Z; OTS stamped (pending Bitcoin confirmation).
- Preconditions before the bench: health PC HEALTHY (one transient "gpu not visible" DOWN on the first check, recovered on retry), no reservation, `nvidia-smi` 453 MiB / 0 %, no wsl.exe or ffmpeg.exe.
- Run `rtx4090-20261118a`: 56 measurement lines, 0 skips, 0 anomalies, exit 0, about 1 minute. 3 lines have empty `kernels` (copy.*: copy-engine memcpy, as the S7 probe said).
- Settled 55 of 55 predictions, all `ok`, `order_witness: self`, tier T0. Report: `reports/v0.1-rtx4090.md` on `ledger`.
- Card update (committed after the lead's decision of 18 Nov 2026): measured numbers are stored NEXT TO the spec numbers, never over them. Schema (additive, `MeasuredValue`): each card field may carry a `measured` sub-key {value, provenance: measured, run_id, workload_id, source = ledger path@commit, date, note}. `value`, `provenance: spec`, `source` and `date` stay as the datasheet gave them; predictors keep reading `value` (spec_roofline is "target card only, datasheet numbers" in v2/v3). v2 only says "spec numbers become measured numbers" (B2); this reading keeps both, as the lead required. Verified: the card minus its `measured` keys equals the card at HEAD. rtx4090 now holds: bandwidth 918.6 GB/s (91.1% of 1008, copy.1GiB), bf16 165.1 TFLOPS (100.0%, gemm 8192), fp8 337.0 TFLOPS (102.0%, gemm 4096), run `rtx4090-20261118a`.
- The two pinned tests in `tests/test_cards.py` were NOT edited: with the side-by-side design the spec value stays, so both still pass unchanged. The measured rules live in a new file `tests/test_cards_measured.py` (provenance measured, spec value still present with URL source, the run exists on `origin/ledger` for that chip). No assertion was weakened and no build-phase relief was needed for tests.
- fp8 337.0 > 330.3 TFLOPS, investigated without a new GPU run: (1) FLOP count is `2*m*n*k` in `bench/common.py` and `workloads.analytic` (a test already pins them equal); (2) the timer is CUDA events, median of 50, IQR under 0.2% (0.4076 ms, IQR 0.4076-0.4080); (3) the profiler trace names `sm89_xmma_gemm_e4m3bf16_e4m3f32_f32_tn_n_tilesize64x128x64`: a real fp8 e4m3 kernel with fp32 accumulate (the 330.3 figure is the fp32-accumulate dense peak; 660.6 is fp16 accumulate); (4) the datasheet figure is arithmetic-consistent: 330.3e12 / (128 SMs x 2520e6) = 1024 flop/clk/SM, same as the 165.2 bf16 x 2; (5) the env capture shows an SM clock of 2595 MHz against the 2520 MHz boost clock the peak uses, and 330.3 x 2595/2520 = 340.1, so every fp8 shape (294-341 TFLOPS, best 341.0 on 2048x4096x12288) sits at or just under the clock-scaled peak. Residual: the clock was captured at suite start with the GPU idle (throttle reason 0x1), not under load; the note on the field says so.
- Build-phase relief used: `tests/test_loop.py` (my own file from the S13 glue commit `3a203e4`) was edited because its card-update test described the overwrite design the lead replaced; the new test asserts more (spec side unchanged, same-run no-op, later run replaces only `measured`). No other existing test changed.

## User documentation (18 Nov 2026, straight to `main`, no PR: build phase)
Files: `README.md` (rewritten), `docs/HOW-TO-USE.md`, `docs/PLAN-STATUS.md`, `docs/IDEAS.md`, `docs/ARCHITECTURE.md`. Docs only: no code, test, gate or config file changed.
- Every command in `README.md` and `docs/HOW-TO-USE.md` carries a "Run status" label (`ran (repo)`, `ran (sandbox)`, `not run` with the reason). Commands that write to the ledger (`freeze`, `store-run`, `settle`, `report`, `card update`, `modal_app.py --launch`) were run only in a throwaway clone whose `origin` was a local bare repository (real sigstore TSA and real OpenTimestamps calendars, hash only). The real `ledger` branch was not touched; `git -C .ledger status` stayed clean.
- The GPU bench, the PC runner and a real Modal launch were not run (no GPU, no Modal, no spend).
- Rough edges found and NOT fixed (listed in `docs/HOW-TO-USE.md` section 14): tracebacks for an unknown chip or a missing file; `modal_app.py --launch --yes-spend` books the run before it checks that `modal` imports; no command stores an upgraded OTS proof; no `score`/`spend`/`verify` command; `RENTED` in `settle.py` differs from `RENTED_PROVIDERS` in `runner_gate.py`; the `dedupe.py` docstring shows `KEY URL...`.
- Finding for the plan: `gates/check_attribution.py` and `gates/check_approval.py` accept only `modimorph`, so the repository cannot take other authors as written. Logged in `docs/PLAN-STATUS.md` section 6 as an open item.
- The README results table is copied by hand from `reports/v0.1-rtx4090.md` on `ledger` (commit `cff43cb`). v3 section 4.2 wants it generated from the ledger; no generator exists yet.
- Mermaid blocks were not rendered: `@mermaid-js/mermaid-cli` is not in the npm cache and the rule is to download nothing big on the Mac. Syntax was checked by eye only (all labels quoted).
- Build-phase relief used: `make gate-build`. The diff budget (400 changed lines outside `research/`) counts the docs; the `ALLOWED (build phase)` line is logged by the gate. No protected path was edited.

## Issue #17 integrity hardening (20 Nov 2026, straight to `main`, no PR: build phase)
- Append guard (line 1): `Ledger.check_append` runs `verify_chain` and checks that `origin/ledger:ledger/<file>` is a byte prefix of the local file, before every chained append (`Ledger.append`, and once at the top of `settle_run` so nothing is written, not even the provider record). The remote copy is fetched once per file per `Ledger` object. A failed fetch (offline) uses the last remote-tracking ref; the push fails anyway when the remote is unreachable.
- Run file (line 2): a repeated workload line or a `run_id` that differs from the file name fails `workload_env` for that workload. No line of a repeated workload is used.
- Go-bar item 1 (line 3): `Settlement.order_proven` (additive, `bool | None`, `None` in older rows; readers derive `ok and order_witness == provider`). Reports print `go-bar item 1: FAIL (N target records)` when N settled records on a non-T0 chip lack a proven order. It counts valid and invalid records alike.
- Rough prior (line 7): `ALLOWED_PREDICTORS` in `schema.py` is the one list of (name, tier) pairs. `PredictorRef` and `freeze` refuse others. Score and report treat a cell as a rough prior when its frozen tier is `rough_prior` or its name is a registered rough prior (the name test stays because existing score tests build `eff_transfer` records with tier `baseline`). `Cell.predictor_tier` is new and not part of the cell key.
- Stable ids (line 8): `Prediction.compute_id` hashes only the fields present in the stored record (`exclude_unset`); `make_prediction` rebuilds from the full dump so every field it writes is hashed. Tests use the real S13 manifest, prediction file and first settlement row (`tests/fixtures/s13/`, copied from `origin/ledger`). The manifest hash was already stable (it is the sha256 of the stored file bytes).
- check_ledger re-run (line 4): `settle.py` now exposes `gather_facts` and `evaluate` (the six checks as a pure function over stored files). `settle_run` and `check_ledger` use the same code, so a doctored settlement fails with the check named. `bookkeeping_ancestry` is skipped in the re-run (it compares with `origin/ledger`), and so is every network call; both are printed as skipped. `settlement_problems` now reads the LAST line of a workload (the one settle reads).
- Abstention grace (line 4): a freeze with no settlement whose listed abstention rows are still missing fails after 24 h (`--grace-hours`). It runs only when the caller passes `now`; the command line does.
- OTS (lines 4, 5): `ots_state` reads a `.ots` file offline (header, committed sha256, Bitcoin attestation tag, block height). It does NOT check the Bitcoin attestation against a block header; `ots verify` does, needs the network, and runs only with `--ots-verify`. Pending-attestation and Bitcoin tag bytes are those of python-opentimestamps; the pending tag was checked against the real S13 proof. OTS problems are judged only when `now` is passed (the tests' fake `ots` writes a placeholder, not a proof). A headline manifest (an ok settlement on a rented chip) needs a proof and may stay pending for 3 days (`--ots-grace-days`).
- `chipcast ots-upgrade` runs `ots upgrade` on every pending `.ots` under `ledger/`, keeps only proofs that still commit to their own file and read as confirmed, restores the others, and commits and pushes the rest to `ledger`. `check_ledger` lets a `.ots` file change only to an upgrade of the same proof (same digest, never confirmed to pending).
- Ledger history scan (line 6): `ledger.yml` runs `gitleaks git --log-opts "HEAD"` with main's `.gitleaks.toml` over the whole `ledger` history, after the checksummed gitleaks 8.30.1 install. By hand on 20 Nov 2026, `gitleaks git --log-opts origin/main` scanned 47 commits and `--log-opts origin/ledger` scanned 6: no leaks in either. A push trigger reads the workflow from the pushed branch and `ensure_scan_config` never overwrites an existing copy (a pinned test), so `Ledger.sync_workflow` / `chipcast sync-workflow` copies main's `ledger.yml` to `ledger` in a commit of that one file.
- First freeze OTS proof (line 5): `chipcast ots-upgrade` upgraded the manifest and measurement proofs of the S13 run on 20 Nov 2026 (ledger commit 55d5fef). `ots info` shows BitcoinBlockHeaderAttestation at blocks 976330, 976331 and 976355. `ots verify` needs a Bitcoin node (none on the Mac) and was not run; the offline reader checks structure and digest only. The ledger CI run for that push was green.

## Issue #7 scoring, report, spend and predictor follow-ups (20 Nov 2026, straight to `main`, no PR: build phase)
- Non-finite numbers and dates (line "Reject NaN, inf and impossible dates"): `_Strict` sets `allow_inf_nan=False`, so every float of every record refuses NaN and inf (also in JSON text). `UtcStamp` and `DateStr` keep their regex and add a calendar check (`2026-13-45T99:99:99Z` fails). `load_records_counted` refuses a settlement or measurement with a non-finite number and counts it; `exclusion_reason` also drops a non-finite `Rec`. Both count under "Excluded records". `load_records` stays as a wrapper that returns only the records.
- Several chips per tier (line "Scoring with several chips per tier"): I chose to cluster the bootstrap on the workload FAMILY across chips (the review's second option), not to stratify by chip. A family on two chips is one cluster, so the interval is wider (6 families, 2 chips: [7.5, 27.5] against [10.0, 25.0] with (chip, family) clusters). Stratifying by chip would keep the chip counts fixed and could give a narrower interval, which is the wrong direction for correlated errors. With one chip the draw sequence is identical to before. The rank bar is also read per chip (`rank_by_chip` in the cell metrics; `rank_accuracy` stays as the pooled view). With several chips the report prints one rank line per chip and `rank bar: NOT MET` when any chip has fewer than 30 counted pairs. `n_chips` per tier counts distinct chips over the cells (`Cell.chips`); a multi-chip tier prints `MULTI_CHIP_SENTENCE` instead of the one-chip sentence. `k` prints as a range when freezes with different k are pooled (`k_range`; `k` stays the maximum).
- Report labels (line "Report: label supply-limited cells"): only `b300` may use n >= 20 (`SUPPLY_LIMITED_CHIPS`); the row and every bar of such a cell end with "(insufficient supply)". `chipcast report --supply-limited b300` is explicit: the default stays the strict n >= 30. Settlements whose prediction is in no manifest are counted under "Excluded records". The family of a record is read from `suites/<suite>.yaml` of the suite the prediction names (suite v0 from the code); an unreadable suite file falls back to the kind. The rank accuracy carries "Wilson over pairs, optimistic" in the table and on the bar line.
- Build-phase relief used: `src/chipcast/score.py` is protected, so this commit is checked with `make gate-build`.
