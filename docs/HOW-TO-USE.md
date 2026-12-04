# How to use chipcast

Step-by-step use of every tool in the repository. Each step has a purpose, the exact command, the output shape to expect and what a failure looks like.

**Run status labels.** Every command block ends with one label.
- `ran (repo)`: run in the repository on 18 Nov 2026. The output shape below is real.
- `ran (sandbox)`: run in a throwaway clone whose `origin` was a local bare repository. The real sigstore service and the real OpenTimestamps calendars were used. The real `ledger` branch was not touched. Numbers in sandbox output are not results.
- `not run`: not run here. The reason follows the label (needs a GPU, needs Modal, needs the PC).

**Terms.** *Freeze*: write predictions, stamp them, push them to the `ledger` branch. *Manifest*: the file that lists the frozen prediction files and their hashes. *TSA*: the RFC 3161 timestamp authority at `timestamp.sigstore.dev`. *OTS*: OpenTimestamps, a second witness anchored in Bitcoin. *Settle*: compare a measurement with its frozen prediction and run six checks. *Held out*: the chip and workload were not measured before the freeze. *Tier*: T0 own machine, T1 Hopper, T2 Blackwell. *Cell*: one row of a report table.

Run every command from the repository root. The `chipcast` command reads `cards/` and `suites/` from the current directory.

## Contents
1. [Before you start](#1-before-you-start)
2. [The `chipcast` command](#2-the-chipcast-command)
3. [A full loop on the own RTX 4090](#3-a-full-loop-on-the-own-rtx-4090)
4. [Bench kit](#4-bench-kit)
5. [Runners](#5-runners)
6. [Witness: TSA and OpenTimestamps](#6-witness-tsa-and-opentimestamps)
7. [Spend and the 4090-first rule](#7-spend-and-the-4090-first-rule)
8. [Gates](#8-gates)
9. [CI workflows](#9-ci-workflows)
10. [Hooks](#10-hooks)
11. [Source scripts](#11-source-scripts)
12. [How to add things](#12-how-to-add-things)
13. [Troubleshooting](#13-troubleshooting)
14. [Known broken or rough](#14-known-broken-or-rough)
15. [After v0.1.0: how a change lands](#15-after-v010-how-a-change-lands)

## 1. Before you start

| Tool | Version | Needed for | Check |
|---|---|---|---|
| `uv` | 0.11.16 | everything | `uv --version` |
| Python | 3.12 | everything (uv fetches it) | `cat .python-version` |
| `git` | any recent | everything | `git --version` |
| `gitleaks` | exactly 8.30.1 | `make gate`, the secret gate, the pre-commit hook | `gitleaks version` |
| `ots` (opentimestamps-client) | 0.8.0 | the OTS stamp in `freeze` and `store-run`; if it fails, the stamp is skipped and `ots_ok=False` is printed | `ots --version` |
| `modal` client | 1.6.3 for a launch (`uv run --with modal==1.6.3`, `make bench-modal` does it); any recent `modal` CLI for `settle` | a real Modal launch and the provider-time read in `settle` | `modal --version` |
| `ssh` alias `pc`, WSL Ubuntu-24.04 with a torch 2.14.1 venv | maintainer's setup | `runners/pc4090.sh` | not checkable by others |
| `gh` | any recent | reading CI runs | `gh --version` |

`gitleaks` is a binary. Download v8.30.1 from the gitleaks releases page and check it against the release's checksums file. `ots` installs with `uv tool install opentimestamps-client==0.8.0`. `modal` is not a project dependency.

```bash
gitleaks version        # 8.30.1
ots --version           # v0.8.0
modal --version         # modal client version: 1.6.2
uv sync --frozen        # Checked 27 packages in 7ms
```
Run status: ran (repo).

Secrets live only in environment variables, the OS keyring, `~/.modal.toml` (made by `modal token new`) and CI secrets. Never put one in a tracked file. The secret gate fails the commit if you do.

## 2. The `chipcast` command

`uv run --frozen chipcast --help` lists fifteen commands (`card` has two subcommands, `lint` and `update`). `python -m chipcast.cli ...` does the same.

```bash
uv run --frozen chipcast --help
```
Expected: `usage: chipcast [-h] {card,predict,freeze,store-run,settle,ots-upgrade,schema-export,check-run,ots-stamp,sync-workflow,report,score,spend,verify,readme-table} ...` and one help line per command.
Run status: ran (repo).

Errors: an expected failure prints one line, `error: <reason>` on stderr, and exits 1: a missing file, an unknown chip (`error: cannot read cards/nochip.yaml: no such file (unknown chip? the cards are in cards/)`), a ledger or settle refusal. A traceback means a bug. `predict`, `freeze`, `store-run` and `settle` keep their own `predict:`, `freeze:` prefixes for the refusals they already explained.

### 2.1 `card lint`
Purpose: check every hardware card against the schema. Rules: the file name equals `chip`; every non-null field has a source and a real past date; a `spec` source is an http(s) URL; null fields carry no source; numbers are positive.

```bash
uv run --frozen chipcast card lint                # all of cards/*.yaml
uv run --frozen chipcast card lint cards/rtx4090.yaml
```
Expected output:
```
OK   cards/b200.yaml (10 sourced fields, 3 null)
...
5 of 5 cards pass
```
Exit code 0. A failure prints `FAIL cards/x.yaml` and one `  - field: problem` line per problem, then `N of M cards pass`, exit code 1.
Run status: ran (repo).

### 2.2 `predict` (dry run)
Purpose: count what `freeze` would predict. Writes nothing.

```bash
uv run --frozen chipcast predict --chip rtx4090
```
Expected:
```
55 predictions, 1 abstentions (nothing written)
  abstain spec_roofline launch.empty: launch has no FLOPs and no bytes; a roofline does not apply
```
Options: `--suite` (default `v0`), `--predictors` (default `spec_roofline`), `--version` (label for the dry run). `spec_roofline` reads the card only. `wave_scaling` and `eff_transfer` start from a settled 4090 run read from the ledger (`--source-run RUN_ID`, default the newest settled run; its stored file is re-verified against its TSA token) and name that run and the sha256 of its stored file in `inputs.src_card`. For `--chip rtx4090` they exit 1 with `predict: eff_transfer needs a source measurement on another chip; only spec_roofline can predict the first 4090 loop`. `eff_transfer` abstains on a workload that fails a slice precondition; each abstention has its reasons and `freeze` lists it in the stamped manifest. An unknown `--chip` prints a Python traceback ending in `FileNotFoundError ... cards/<chip>.yaml` (see section 14).
Run status: ran (repo).

### 2.3 `freeze`
Purpose: predict, stamp and push. This is the step that fixes your predictions in time.

```bash
uv run --frozen chipcast freeze --chip rtx4090
```
Expected, one line:
```
freeze_id=v0.rtx4090.20261117T221743 predictions=55 abstentions=1 tsa_gen_time=2026-11-17T22:17:43Z ots_ok=True ledger_commit=75c0169cec9cc46928e141f1beea1ffaaa2d2388
```
Steps inside: write prediction files and manifest; RFC 3161 stamp (fatal on failure: "no stamp, no freeze"); OTS stamp (not fatal); commit and push to `ledger`; then write the stamped abstentions in a second ledger commit. The predictor `version` is the first 12 hex characters of `HEAD`.

Preconditions, each with its real refusal message:
- The working tree must be clean: `freeze: the working tree is not clean; commit before you freeze`.
- `HEAD` must be on `origin/main`: `freeze: HEAD e2a8e3b8e6cd is not on origin/main; push before you freeze`.
- The sigstore service must answer: `freeze: no stamp, no freeze: network error for https://timestamp.sigstore.dev/api/v1/timestamp: ...`. A refused freeze leaves the ledger worktree clean and a retry works.

Never run `freeze` twice to "try it" on the real ledger. Every freeze is permanent and must be settled or reported as unsettled. Use a sandbox clone to practise (section 3).
Run status: ran (sandbox).

### 2.4 `store-run`
Purpose: stamp the exact bytes of a measurement file and store it on `ledger`.

```bash
uv run --frozen chipcast store-run --chip rtx4090 --run-id rtx4090-20261118a --file runs/rtx4090-20261118a/measurements.jsonl
```
Expected: `stored run rtx4090-20261118a: tsa_gen_time=2026-11-17T22:17:59Z ots_ok=True`. It stores `<run_id>.jsonl`, `.tsr` and `.ots` under `ledger/measurements/<chip>/` and commits. An empty file, or a failed TSA call, stops with `store-run: ...` and exit 1. A missing `--file` path prints a traceback (section 14).
Run status: ran (sandbox).

### 2.5 `settle`
Purpose: score one run against one freeze with six checks.

```bash
uv run --frozen chipcast settle --freeze-id v0.rtx4090.20261117T221743 --run-id sbx-run-a
```
Expected:
```
settled 55 records, ok=55, not ok=0
order_witness: ['self'] tier: ['T0']
unsettled predictions: 0
```
If a check fails, an extra line `failed checks: {'name': count}` appears. The checks are `prediction_hashes`, `manifest_tsa`, `order`, `measurement_tsa`, `workload_env` and `bookkeeping_ancestry`. Settling the same pair again prints `settled 0 records` (already settled; nothing is added). A wrong run id prints `settle: measurement file for run nope not found`, exit 1. A wrong freeze id prints `settle: manifest nofreeze not found`.

For a rented chip, `settle` fetches the provider job record with `modal app list --json`. Run it right after the app stops, because the retention time of a stopped app is not verified.
Run status: ran (sandbox).

### 2.6 `report`
Purpose: score the whole ledger and write `reports/<name>.md` and `.json` on `ledger`.

```bash
uv run --frozen chipcast report --name my-report --title "My report title"
```
Expected: `wrote reports/my-report.md ledger_commit=<40 hex>`. Each call writes a new ledger commit, so use a new name. The report starts with the bootstrap line (`2000 resamples, seed 20261117`), then one table per tier, then the rough-prior section. Every cell with n < 30 or fewer than 5 families prints `INSUFFICIENT (n=..., families=...), do not trust` and no number.

What the report prints with several chips in one tier (20 Nov 2026, tested on synthetic records only, no second chip is measured yet): `n_chips` counts distinct chips; the interval is a bootstrap over workload families, where a family on two chips is one cluster; the rank bar is read per chip and prints `rank bar: NOT MET` when a chip has fewer than 30 pairs; `k` is a range when pooled freezes differ. The rank interval carries "Wilson over pairs, optimistic". Records with a NaN or inf, and settlements whose prediction is in no manifest, are counted under "Excluded records".

`--supply-limited b300` lets B300 cells use n >= 20; such a row and its bars end with "(insufficient supply)". Any other chip name is ignored.
Run status: ran (sandbox); the several-chip and supply-limited output ran in unit tests only.

### 2.7 `score`
Purpose: score the ledger and print the report on screen. It writes no file, makes no commit and pushes nothing, so it is the way to look at the numbers before `report` publishes them. It has a use beyond `report` for that reason only.

```bash
uv run --frozen chipcast score
```
Expected: the report text, starting with `# chipcast score (not published)` (change it with `--title`). On 20 Nov 2026 the T0 row for `spec_roofline`, all kinds, shows `n 44`, `MdAPE 11.5% [9.0%, 16.3%]`, the same numbers as the first report. `--supply-limited b300` works as in `report`.
Run status: ran (repo, real ledger, 20 Nov 2026).

### 2.8 `spend`
Purpose: month spend, open runs and the room under the caps, read from `ledger/runs.jsonl` and `ledger/spend.jsonl`. It reads only.

```bash
uv run --frozen chipcast spend [--month YYYY-MM] [--budget config/budget.yaml]
```
Expected on 20 Nov 2026 (two H100 runs billed): `month total: $0.06 (billed $0.06, open estimates $0.00); month cap $500.00, remaining $499.94`, `v0.1 cap: rented total $0.06 of $5.00, remaining $4.94 (no end date)`, `open runs: 0` and the two runs counted in the month. With an open run it lists each open run with its estimate and question, then every run counted in the month with its estimate and billed amount. A billed run counts at its bill, an open run at its estimate, the same way `check` counts them. The report (`report`, `score`) carries the same numbers as the section "Spend: spent vs needed" when the repository has `config/budget.yaml`.
Run status: ran (repo, real ledger, 20 Nov 2026: two billed H100 runs, $0.06 of the $5.00 v0.1 cap).

### 2.9 `card update`
Purpose: store measured numbers next to the datasheet numbers. It writes into `cards/<chip>.yaml` and does not commit. The spec `value`, `provenance`, `source` and `date` are never changed. The best achieved bandwidth (copy workloads) and dense bf16 and fp8 peaks (square GEMMs) go into each field's `measured` sub-key.

```bash
uv run --frozen chipcast card update rtx4090 --from runs/rtx4090-20261118a/measurements.jsonl --run-id rtx4090-20261118a --source "ledger/measurements/rtx4090/rtx4090-20261118a.jsonl@bbdc557264aa"
```
Expected:
```
updated mem_bandwidth_gb_s: spec 1008, measured 918.6 (copy.1GiB)
updated peak_tflops.bf16: spec 165.2, measured 165.1 (gemm_bf16.8192x8192x8192)
updated peak_tflops.fp8: spec 330.3, measured 337.0 (gemm_fp8.4096x4096x4096)
3 fields updated
```
The command edits the text of the card in place: it inserts or replaces only the `measured` block of each field, so a note that was wrapped by hand, a comment or any other line stays byte for byte (a no-op update changes zero lines). Running it again for the same run id prints `0 fields updated`. Options: `--note FIELD=TEXT` (repeatable), `--cards-dir`. Commit the card yourself afterwards, and run `card lint`. The `--source` value names the stored run and the ledger commit.
Run status: ran (sandbox).

### 2.10 `verify`
Purpose: run `gates/check_ledger.py` on a checkout of the `ledger` branch, the same check `ledger.yml` runs in CI. It reads only.

```bash
uv run --frozen chipcast verify [--root .ledger] [--prev <git ref>] [--ots-verify]
```
Expected: `OK   check_ledger` and exit 0 (notes first, one per manifest proof). The default root is the `.ledger/` worktree. Without a checkout: `error: no ledger checkout at .ledger; pass --root DIR, or run a ledger command once (it creates .ledger)`, exit 1. A failure prints `FAIL check_ledger` and one line per problem, exit 1. `--ots-verify` needs the `ots` program and the network.
Run status: ran (repo, a checkout with only `ledger/.keep`, and one with a broken chain).

### 2.11 `readme-table`
Purpose: the results table in `README.md` is generated, not typed. The README holds one block between `<!-- results-table:start report=<name> ledger=<ledger commit> -->` and `<!-- results-table:end -->`. The table is `reports/<name>.json` as it was at that ledger commit, rendered by `src/chipcast/readme_table.py`.

```bash
uv run --frozen chipcast readme-table            # check: exit 0 or a line with the first difference
uv run --frozen chipcast readme-table --write    # rewrite the table body from the report
```
Expected: `OK   README results table equals the ledger report`. After a hand edit of a number: `error: the README results table differs from reports/v0.1-rtx4090.json at ledger commit cff43cb; regenerate it with `chipcast readme-table --write``, exit 1, and a second line with the first differing table line. The gate `check_readme_table` (in `make gate`) runs the same check, so a drifting table fails CI. To show a newer report: change `report=` and `ledger=` in the start line, then run `--write`. The ledger commit must be in the clone (`git fetch origin ledger`); a missing commit fails, it never skips. A rough-prior cell never appears in the table.
Run status: ran (repo: check, then a hand edit, then `--write`).

### 2.12 `make` targets
Thin wrappers of the commands above, with the arguments of the plan. `make -n <target> ...` prints the call and runs nothing.

| Target | Calls |
|---|---|
| `make predict CHIP=h100_sxm SUITE=v0 PREDICTORS=spec_roofline,eff_transfer MODE=zero_shot` | `chipcast predict --chip ... --suite ... --predictors ...` (dry run). `SUITE` defaults to `v0`, `PREDICTORS` to `spec_roofline`. Only `MODE=zero_shot` exists; another mode stops make |
| `make freeze CHIP=... [SUITE=] [PREDICTORS=]` | `chipcast freeze ...` |
| `make bench-modal CHIP=h100_sxm FREEZE_ID=<id> QUESTION="why this chip" [RUN_ID=<id>] [YES_SPEND=1]` | `runners/modal_app.py --launch ...`. It adds `--yes-spend` only for exactly `YES_SPEND=1`; without it the launch stops after its checks |
| `make settle FREEZE_ID=<id> RUN_ID=<id>` | `chipcast settle ...` |
| `make report NAME=<name> TITLE="..." [SUPPLY_LIMITED=b300]` | `chipcast report ...` |

A missing required variable stops make with `<VAR> is required`.
Run status: `make -n` ran (repo); no target was run for real.

### 2.13 `ots-stamp`
Purpose: add the OpenTimestamps proof to a stored manifest that has none. `freeze` writes the manifest and the TSA token first; when too few OpenTimestamps calendars answer that minute, it logs the failure and the manifest has no `.ots` file. This command stamps the stored manifest later and stores the proof on `ledger`. It never changes a manifest.

```bash
uv run --frozen chipcast ots-stamp --freeze-id v0.rtx4090.20261120T150226
```
Expected: `ots-stamp: proof added; ledger_commit=<sha>`, or `ots-stamp: <freeze id> already has a proof` (exit 0, nothing written). An unknown freeze id gives `error: manifest <id> not found`, exit 1.
Run status: ran (repo, real calendars, 20 Nov 2026: second 4090 freeze and H100 freeze). The "already has a proof" line was not run.

### 2.14 `sync-workflow`
Purpose: `ledger.yml` runs from the workflow file of the pushed branch. After a change to `ledger.yml` on `main`, this command copies it to the `ledger` branch once.

```bash
uv run --frozen chipcast sync-workflow
```
Expected: `ledger_commit=<sha>`, or `ledger.yml on ledger already matches main`. A refusal prints `sync-workflow: <reason>` and exits 1.
Run status: not run here (read from the code).

### 2.15 `schema-export` and `check-run` (outside harnesses)
Purpose: let a bench written elsewhere learn the exact shape of a measurement line and check its run file against a freeze before `store-run`. Flow outside the harness: `schema-export` -> your harness emits lines -> `check-run` -> `store-run`.

```bash
uv run --frozen chipcast schema-export --out schemas/
uv run --frozen chipcast check-run --file runs/<run_id>/measurements.jsonl --freeze-id <freeze_id>
```
Expected: `schema-export` writes `measurement.schema.json` and `workload.schema.json` (`$id` `chipcast.measurement/v1`, `chipcast.workload/v1`, sorted keys); without `--out` it prints both in one JSON object. `check-run` prints `check-run: ok, N line(s) match freeze <id>` and exits 0, or one line per problem and exits 1:
```
line 3: freeze_sha: 'ff..' != 'ab..'
line 2: workload_id: 'x' not in freeze <freeze_id>
line 1: provider: provider pc4090 and chip rtx4090 go together ...
```
`check-run` writes nothing: no ledger entry, no file, no network. Run it in the repo that holds the `.ledger/` worktree of the freeze. It checks each line with the `Measurement` model, then `freeze_id`, `freeze_sha` (the ledger commit that holds the manifest), `workload_id` (one of the frozen predictions) and `chip`; a repeated (run_id, workload_id) fails. It does not verify the TSA token; `settle` does.
Run status: ran (tests/test_cc1_contract.py).

## 3. A full loop on the own RTX 4090

Order matters. A measurement may calibrate only a freeze made after it.

1. Commit and push all code. The tree must be clean and `HEAD` must be on `origin/main`.
2. `uv run --frozen chipcast freeze --chip rtx4090` and note the `freeze_id`.
3. Measure (needs the PC and a GPU; runs about 1 minute):
   ```bash
   mkdir -p runs && nohup bash runners/pc4090.sh <freeze_id> <run_id> > runs/<run_id>.log 2>&1 &
   ```
   Result: `runs/<run_id>/measurements.jsonl` (56 lines) and `runs/<run_id>/notes.log`.
4. `uv run --frozen chipcast store-run --chip rtx4090 --run-id <run_id> --file runs/<run_id>/measurements.jsonl`
5. `uv run --frozen chipcast settle --freeze-id <freeze_id> --run-id <run_id>`
6. `uv run --frozen chipcast report --name <name> --title "<title>"`
7. Optional: `chipcast card update ...`, then `card lint`, `make gate`, commit.

Steps 2 and 4 to 7 ran in a sandbox clone with a copy of the first real measurement file whose `freeze_id` and `freeze_sha` were relabeled to the sandbox freeze. Step 3 needs the PC.
Run status: step 3 not run (needs the maintainer's PC and an RTX 4090); the rest ran (sandbox).

To practise safely, make a sandbox: `git clone --bare . /tmp/x/origin.git && git clone /tmp/x/origin.git /tmp/x/work`, set `user.name` and `user.email` in `/tmp/x/work`, then run the loop there. The ledger commits go to the local bare repository.
Run status: ran (sandbox).

## 4. Bench kit

Purpose: time every workload of suite v0 the same way on every chip. It needs `pyyaml` and, for a real run, torch and a GPU. It does not import `chipcast`.

### 4.1 Dry run (no GPU, no torch)
```bash
uv run --frozen python bench/run_suite.py --dry-run | wc -l
uv run --frozen python bench/run_suite.py --dry-run --only copy.64MiB,launch.empty
```
Expected: stderr says `dry run: 56 workloads` (`2` with `--only`). Stdout has one JSON line per workload with `workload_id`, `kind`, `dtype`, `flops`, `bytes` and an empty `kernels` list. `wc -l` prints `56`.
Run status: ran (repo).

### 4.2 Real run
```bash
python bench/run_suite.py --suite suites/v0.yaml --chip rtx4090 --card cards/rtx4090.yaml \
  --provider pc4090 --run-id R --freeze-id F --freeze-sha S
```
Measurement JSONL goes to stdout and notes to stderr. Per workload: 10 warm-up calls and 50 timed calls (CUDA events, one process run), then one untimed profiler pass for the kernel names and launch shapes. Profiler time never enters a timed number.

GEMM lines also carry the SM clock under load (issue #7, 20 Nov 2026): right after the timed loop the bench queues about one second of the same GEMM, reads `clocks.sm` and the throttle reasons while the queue runs, and stores them in that line's `env` as `loaded_sm_clock_mhz`, `loaded_throttle_reasons` and `loaded_busy_ms`. The clock at suite start (`env.sm_clock_mhz`) is an idle read. A GEMM too short to keep the GPU busy for half a second gets no sample, and a clock that cannot be read prints `LOADCLOCK unavailable` on stderr and leaves the fields out. Lines from before this change do not have the fields. Run status: ran in unit tests with a fake `torch` and a fake `nvidia-smi`; no GPU run has read a real loaded clock yet, so the 4090 fp8 note (337.0 against 330.3 TFLOPS) still rests on the idle read.

Missing arguments: `run_suite.py: error: a real run needs: --chip, --card, --provider, --run-id, --freeze-id, --freeze-sha`. On a machine without torch the run stops with `ModuleNotFoundError: No module named 'torch'` (checked on the Mac). Do not install torch on a laptop for this.

Stderr notes:
- `SKIP {json}`: the workload cannot run on this torch or chip (for example fp8). No measurement line is written. Never fake one.
- `ENVINFO {json}`: arch list and backend flags.
- `STOP ...` and exit code 3: the smoke gate failed. The 1 GiB copy reached under 70% of the card bandwidth, or the 8192 bf16 GEMM reached under 50% of the dense peak. That line carries `anomaly`, and `settle` fails `workload_env` for it. Fix the machine (clocks, power limit, another process on the GPU) and measure again under a new freeze.
Run status: not run (needs a GPU and torch 2.14.1+cu130). The argument error and the torch error were run on the Mac.

## 5. Runners

A runner refuses to start unless the freeze is valid. The shared gate is `chipcast.runner_gate`.

### 5.1 The launch gate
```bash
uv run --frozen python -m chipcast.runner_gate check --freeze-id v0.rtx4090.20261117T214513 --chip rtx4090
```
Expected: one JSON line with `app_name`, `chip`, `freeze_id`, `freeze_sha`, `manifest_sha256`, `t_freeze_tsa`. Exit 0. It fetches `origin/ledger`, verifies the manifest token offline against the pinned root, and checks that the manifest is on `origin/ledger`.
Failure: `REFUSED: v0.rtx4090.20990101T000000: manifest or token missing`, exit 2. A freeze of another chip prints `REFUSED: ... is not a freeze of chip ...`.
Run status: ran (repo).

### 5.2 `runners/pc4090.sh` (own RTX 4090)
Usage: `runners/pc4090.sh <freeze_id> <run_id> [--dry-run] [-- extra run_suite.py args]`.

Steps: (1) the launch gate; (2) the hotspot guard `net_guard.ps1` on the PC; (3) copy `bench/`, the suite and the card (a few KB) to `C:\cluster\chipcast` on the PC; (4) run `bench/run_suite.py` in WSL; (5) write `runs/<run_id>/measurements.jsonl` and `notes.log`. Nothing is downloaded on the PC or the Mac.

```bash
bash runners/pc4090.sh v0.rtx4090.20261117T214513 my-dry-run --dry-run
```
Expected: `gate ok: {...}`, then three `would ...` lines (hotspot guard and copy; the WSL command; the two output files), exit 0. Nothing is contacted and `runs/my-dry-run` is not created.
GPU gate (issue #71): before the first workload `run_suite.py` reads GPU 0 (only GPU 0) up to three times in about 2 s on the PC. If any readable value is over util 10 % or 1536 MiB used, it prints `GPU BUSY (...)` and exits 6 with no measurement; a busy sample counts even when a later read fails. If the GPU cannot be read (no `nvidia-smi`, timeout, `[N/A]`) it prints `NOT CHECKED` and also exits 6. `-- --allow-busy-gpu` runs anyway and writes `env.contaminated: true`; `-- --allow-unchecked-gpu` runs anyway and writes `env.gpu_gate: not_checked`. The lines are written, but `settle` rejects them in check 5 ("contaminated run ..." or "GPU load was not checked ..."), so they are never scored. Limits: `-- --gpu-max-util N --gpu-max-mem-mib N`, or env `CHIPCAST_GPU_MAX_UTIL`, `CHIPCAST_GPU_MAX_MEM_MIB` set on the PC side (a variable set on the Mac does not travel over ssh). A bad limit (nan, zero, negative, text) is refused. Optional owner guard: set `CHIPCAST_GPU_GATE_CMD` on the Mac (a reservation check, for example); a non-zero exit refuses with exit 6 before any copy. Exit 6 is also what `modal_app.py` returns for `STORE REFUSED`; the Modal run is out of scope here and the gate behaves there as the code in `run_suite.py` does (untested on Modal). The dry run prints the gate line but reads no GPU. Run status: unit tests with a fake `nvidia-smi`; not run on the PC.
Failures: `gate refused the run`, exit 2; `GPU BUSY`, exit 6; `net guard refused the run`, exit 99 (the phone-hotspot adapter is up or carries the default route; see section 13); exit 97 or 98: the SSH or copy step failed. Windows ends WSL when the last `wsl.exe` exits, so start runs over 10 minutes under `nohup`. The script assumes the maintainer's setup (SSH alias `pc`, adapter names, `~/plan40-sglang`); other members must adapt it.
Run status: dry run ran (repo); the real run not run (needs the PC and the GPU).

### 5.3 `runners/modal_app.py` (rented chips on Modal)
Chips with a Modal route in `config/chips.yaml`: `h100_sxm` (`H100!`), `h200`, `b200`. B300 has no route (the pinned torch has no `sm_103`).

```bash
uv run --frozen python runners/modal_app.py --dry-run --chip h100_sxm
```
Expected: a JSON plan (GPU string, timeout 1200 s, image pins `torch==2.14.1+cu130`, `pyyaml==6.0.3`, `rfc3161-client==1.0.9`, container checks, the provider-time field) and the line `provider-time field it will read: created_at (...)`. It contacts nothing and costs nothing. `--chip rtx4090` prints `rtx4090 has no Modal route in config/chips.yaml`, exit 2.
Run status: ran (repo).

Launch, in order (the gates run before any money moves):
```bash
uv run --frozen --with modal==1.6.3 python runners/modal_app.py --launch --chip h100_sxm --freeze-id <F> --run-id <R> \
  --question "<why this chip is needed, at least 20 characters>"
# add --yes-spend only after you read the estimate
```
- Without `--yes-spend`: prints `checks passed: estimate $1.71 for <R> on h100_sxm; app chipcast-<16 hex>` and `not launched: add --yes-spend ...`, exit 0 (ran in a sandbox).
- No `--freeze-id`: `REFUSED: a launch needs --freeze-id`, exit 2. No question: `REFUSED by the spend gate: 4090 first: ...`, exit 3. A timeout above 1200 s: `REFUSED: timeout 5000 s is outside (0, 1200] s`, exit 2.
- Before a real launch run the checklist: `uv run --frozen --with modal==1.6.3 python runners/preflight.py --chip h100_sxm --freeze-id <F> --run-id <R> --question "..." --network --run-gates`. It prints PASS or FAIL per check and spends nothing.
- With `--yes-spend`: first checks that `modal` imports (if not: `REFUSED: `modal` is not importable here ... nothing was booked`, exit 4, nothing written), then appends the run to `ledger/runs.jsonl` and pushes, builds the image, runs the function and stores the measurement through the same code as `store-run` (host stamp of the returned bytes, the in-container token verified and kept as `<run>.container.tsr`, OpenTimestamps, and the raw `modal app list --json` answer read while the app is listed, stamped and stored under `ledger/witness/provider/`). It ran once for real on 20 Nov 2026 (run `h100-20261120a`): image build, `add_local_dir`, `serialized=True` and the in-container TSA stamp over Modal's network all worked. Exit 6 (`STORE REFUSED`) keeps the bytes in `runs/<run>/` and means: the GPU time is spent, fix the cause and use `chipcast store-run`, do not launch again.
- Afterwards: run `settle` at once (it settles a (freeze, run) pair only once: check the measurement lines' `provider_job.job_id` equals the app id first, see DECISIONS.md "Issue #2 S15: the first H100 launch"), then close the run with the real bill: `uv run python runners/modal_app.py --close-run <R> --billed-usd <amount from the Modal dashboard>`. An open run counts at its estimate against the $5 cap until you close it.
- Authenticate Modal with `modal token new`. The token goes to `~/.modal.toml`, never into the repository.
Run status: refusals and the estimate ran (sandbox); `--launch --yes-spend` against Modal not run (needs Modal and spends money); `--close-run` ran in a sandbox with a run that never launched.

## 6. Witness: TSA and OpenTimestamps

These are internal steps of `freeze` and `store-run`. You rarely call them by hand.

### 6.1 TSA (RFC 3161)
`freeze` and `store-run` send the sha256 of the file (32 bytes, never the content) to `https://timestamp.sigstore.dev/api/v1/timestamp` and save the token as `<name>.tsr`. The signing chain is archived once per date in `ledger/witness/tsa-chain/sigstore-<date>.crt`. Verification pins the SHA-256 of the sigstore root certificate and the exact leaf subject in `src/chipcast/witness.py`. A chain with no pinned root is refused, and nothing in the ledger can add a trust anchor.

Check that the live service and the pinned trust still work (sends one hash of a test file):
```bash
uv run --frozen pytest tests/test_witness_network.py -m network -q
```
Expected: `1 passed`. `make gate` skips this test on purpose, because CI must not depend on a third party.
Run status: ran (repo).

### 6.2 OpenTimestamps
`ots stamp` runs inside `freeze` and `store-run` and writes `<name>.ots`. The proof is pending for hours until a Bitcoin block confirms it. A failed OTS stamp is logged and prints `ots_ok=False`; it does not stop the freeze in v0.1. Go-bar item 1 needs every headline manifest to carry an upgraded proof before publication.

Inspect and upgrade a proof on a copy (never edit the file on the ledger branch):
```bash
git show origin/ledger:ledger/manifests/<freeze_id>.json > /tmp/m.json
git show origin/ledger:ledger/manifests/<freeze_id>.ots  > /tmp/m.json.ots
ots info /tmp/m.json.ots       # File sha256 hash: 69cb64f0..., then the calendar tree
ots upgrade /tmp/m.json.ots    # Pending confirmation in Bitcoin blockchain  (normal for hours)
```
Expected today for the first freeze: `Calendar https://alice.btc.calendar.opentimestamps.org: Timestamped by transaction ...; waiting for 6 confirmations`, then `Failed! Timestamp not complete`, exit 1. That is "pending", not an error. The file sha256 printed by `ots info` equals the manifest hash in the `app_name` of the launch gate.

`chipcast ots-upgrade [--freeze-id ID] [--no-publish]` runs `ots upgrade` on every pending `.ots` under `ledger/` (manifests and measurements) and prints how many it upgraded and how many are still pending. A proof that no longer commits to its own file, or does not read as confirmed, is restored and listed as failed. The rest are committed and pushed to `ledger`. `check_ledger` lets a `.ots` file change only to a strict extension of the same proof (same digest; every branch of the old proof stays; the new file adds something; never confirmed back to pending).
```bash
uv run --frozen chipcast ots-upgrade
```
Expected on 20 Nov 2026 for the first freeze: `ots-upgrade: already confirmed 0, upgraded 2, still pending 0, failed 0` and `ledger_commit=55d5fef...` (the manifest proof and the measurement proof). A second run prints `already confirmed 2, upgraded 0`.

`gates/check_ledger.py --root .ledger` prints one line per manifest: `ots manifest <freeze_id>: attested (not verified against a block): claims Bitcoin block 976330` or `pending`. It parses the proof as a timestamp tree offline (no trailing bytes; a Bitcoin attestation must sit on a 32-byte hash, not on the bare digest). It never says "confirmed", because it does not check the Bitcoin attestation against a block header: that is `ots verify`, which needs a local Bitcoin node or the network (`--ots-verify` runs it). No Bitcoin node exists on the Mac, so `ots verify` was not run; `ots info` shows the three `BitcoinBlockHeaderAttestation` entries (blocks 976330, 976331, 976355).
Run status: `ots-upgrade` ran (repo, real calendars, 20 Nov 2026); `ots verify` not run (no Bitcoin node).

## 7. Spend and the 4090-first rule

Principle: use the 4090 for everything it can do. Rent a chip only when the question needs that chip. Never rent to use up a budget. Dry runs, bench development, predictor development and smoke tests happen on the 4090 or on the CPU.

`src/chipcast/spend.py` is a library; `chipcast spend` (section 2.8) reads it. `runners/modal_app.py --launch` calls it. Caps are in `config/budget.yaml`: per run $15, per day $40, per month $500, alert at 80% of the month, and the v0.1 cap of $5 for all rented providers together. The v0.1 cap has no end date today. `v0_1_until` in `config/budget.yaml` (a date, inclusive) ends it: after that day only the month caps apply. It is `null` until the owner sets a date. The estimate is `timeout hours x price per hour x 1.3`. For 1200 s on `h100_sxm` at $3.95 that is $1.71.

`check` refuses, in this order: a rented chip with no `question` of at least 20 characters; an estimate over the per-run cap; day or month cap overruns; rented total over the v0.1 cap; spend that reaches 80% of the month cap without an explicit yes. Only provider `pc4090` is free. Any other provider string counts as rented.

The launch path (`modal_app.py --launch`) adds three rules (issue #7, 20 Nov 2026):
- The question must name the chip, by id (`h100_sxm`) or device name (`H100`). A 20-character filler is refused.
- `--owner-ok` no longer lifts the 80% stop. Only a line with the run id in `config/spend_ok.txt` does (`#` starts a comment), and only the owner writes that file. The file is protected: a change goes through a pull request after the tag. The flag is kept so an old call prints a note instead of failing.
- Check and append to `runs.jsonl` run under one file lock (`runs/.spend.lock`), so two launches cannot both pass.

The library function `check` still accepts `owner_ok=True` and has only the length rule: older tests pin both. The rules above live in the launch path, the only caller. Tested with fake ledgers; no real Modal launch ran.

Try the gate without spending (reads the ledger worktree, writes nothing):
```bash
uv run --frozen python - <<'EOF'
import datetime as dt
from pathlib import Path
from chipcast.ledger import Ledger
from chipcast.runner_gate import load_routes
from chipcast.spend import RunRequest, SpendRefused, check, load_budget
led = Ledger.open(Path("."))
routes = load_routes(Path("config/chips.yaml")); b = load_budget(Path("config/budget.yaml"))
now = dt.datetime.now(dt.UTC)
for q in (None, "settle freeze X on H100 because the 4090 cannot run wgmma kernels"):
    try:
        print("OK estimate $%.2f" % check(led, RunRequest("r1", "f1", "h100_sxm", q, 1200), routes["h100_sxm"], b, now))
    except SpendRefused as e:
        print("REFUSED:", e)
EOF
```
Expected: `REFUSED: 4090 first: a rented launch on h100_sxm needs a `question` ...` then `OK estimate $1.71`.
Run status: ran (sandbox).

Not built: the reaper (a scheduled task that kills stray rented instances; v2 section 5.3 layer 2). The monthly "spent vs needed" view exists (`chipcast spend` and the report section) but has only seen synthetic runs. Today the only kill switch is the Modal function timeout (at most 1200 s) and the caps in code.

## 8. Gates

`make gate` runs ruff, `ruff format --check`, pytest and eight gates. It takes about 3 minutes.

```bash
make gate
```
Expected tail:
```
536 passed, 1 deselected in 182.15s (0:03:02)
OK   check_protected
OK   check_sources
OK   check_readme_table
OK   check_no_secrets
OK   check_trust_pin
OK   check_diff_budget
OK   check_attribution
OK   replay

8 of 8 gates pass
```
Exit 0. Needs `gitleaks` 8.30.1 and a fetched `origin` (the diff gates compare with `origin/main`; set `BASE=<ref>` to change it). One deselected test is the sigstore network test.
Run status: ran (repo and a fresh clone).

`make gate-build` is `make gate` plus `--build-phase`. While the tag `v0.1.0` is absent on `origin`, it turns protected-path and diff-budget findings into `ALLOWED (build phase)` lines. It does nothing once the tag exists, or when `origin` cannot be reached. Attribution, secrets, trust-pin, sources and replay have no relief. Log every use in `DECISIONS.md`.
Run status: ran (repo).

You can run one gate alone. All take `--base`, `--head`, `--root`, `--build-phase`, `--history`.

| Gate | Purpose | Command | Failure looks like |
|---|---|---|---|
| `check_protected` | No change to a path in `gates/protected_paths.txt`; `[append-only]` files only grow | `uv run --frozen python gates/check_protected.py --base origin/main` | `FAIL check_protected` / `  - gates/_common.py: modified (protected path)` |
| `check_sources` | `research/sources.jsonl` is canonical, append-only, unique per (id, status); `SOURCES.view.md` equals a fresh render; `UPSTREAMS.md` rules (license allowlist; every "Adapted from" header, in any tracked text file but `research/archive/`, `uv.lock` and binaries, matches a row; after the tag a missing `UPSTREAMS.md` fails) | `uv run --frozen python gates/check_sources.py` | `  - research/SOURCES.view.md is stale: it differs from a fresh render` |
| `check_readme_table` | The results table in `README.md` equals the ledger report its start line names (section 2.11) | `uv run --frozen python gates/check_readme_table.py` | `FAIL check_readme_table` / `  - the README results table differs from reports/...` |
| `check_no_secrets` | gitleaks 8.30.1 on `base..HEAD` (`--history`: all history); secret-looking file names; Modal, LiteLLM and GitHub token shapes and key blocks in tracked text | `uv run --frozen python gates/check_no_secrets.py --base origin/main` | `  - notes.txt:1: looks like a GitHub token (value not printed)` |
| `check_trust_pin` | `trust=` and `tsa_trust=` in production code may only forward the ledger's own value | `uv run --frozen python gates/check_trust_pin.py` | a line naming the file and the keyword |
| `check_diff_budget` | At most 400 changed lines outside `research/` and `uv.lock`, at most 1 new runtime dependency | `uv run --frozen python gates/check_diff_budget.py --base origin/main` | `  - 452 changed lines outside research/ (budget 400)` |
| `check_attribution` | Author and committer of every commit in `base..HEAD` are `modimorph`; no attribution trailer, `@anthropic.com` address, "Generated with" line or `claude.ai/` link | `uv run --frozen python gates/check_attribution.py --base origin/main` | `  - 4ea8bd2f57: author is someone <s@example.com>, not modimorph` |
| `replay` | Re-predicts every settled record with the tree's code; fails on a predictor exception or when the reference predictor's MdAPE rises more than 0.5 percentage points in a chip tier | `uv run --frozen python gates/replay.py --base origin/main` | a line naming the tier and the change |

Each prints `OK   <name>` or `FAIL <name>`, with note lines in brackets. Run status of all eight alone: ran (repo); the failure lines for `check_protected`, `check_no_secrets`, `check_attribution`, `check_diff_budget` and the stale view were reproduced in a sandbox.

Gates outside `make gate` (`chipcast verify` runs the first one on `.ledger`, section 2.10):

```bash
uv run --frozen python gates/check_ledger.py --root .ledger              # OK   check_ledger
uv run --frozen python gates/check_approval.py --comments-file c.json --sha <40 hex>
uv run --frozen python gates/acceptance.py --base origin/main            # markdown table of criteria
uv run --frozen python gates/release_check.py --before <sha>             # noop: version 0.1.0 is not released ...
```
- `check_ledger` checks the ledger branch: hash chains, the prefix property against `--prev <ref>`, every manifest and measurement token, and that each settlement re-derives from the stored files (the six settle checks are run again from stored files; the ancestry check and every network call are skipped and printed as skipped), plus the OpenTimestamps state of every manifest. Failure: `FAIL check_ledger` / `  - chain: settled.jsonl line 1: hash does not match the body (tampered)` / `  - settled.jsonl line 1: abs_pct_error does not re-derive`.
- `check_approval` passes only for a comment by `modimorph` whose body is exactly `/approve <40 hex head sha>`. Failures: `no approval for 6be86a6373: 1 earlier /approve comment(s) name another sha`, or `head sha 'abc' is not 40 lowercase hex characters`. With a pull request, use `--repo OWNER/NAME --pr N --sha <sha>` instead of `--comments-file`. The `comments-file` is the GitHub issue-comments JSON list.
- `check_exception` (owner exception, section 15.1) judges protected paths and the line budget for a pull request: `python3 -I gates/check_exception.py --root . --base origin/main --sha <40 hex> --comments-file c.json --body-file body.md`. It prints `OK   check_exception (success)` with one `WAIVED ...` line per file, or `FAIL check_exception (pending)` / `(failure)` with the reason. CI runs the default branch's copy of it, never the PR's.
- `acceptance` builds criteria from the diff only: cards, predictors, sources, adapted code, version bump, secrets. Offline, criteria that need a web page show `manual`. `--online` fetches every cited card source and looks for the value and unit (needs `pdftotext` for PDFs). With no diff it prints `Path classes in the diff: none`.
- `release_check` decides whether `release.yml` creates a tag (section 9).
Run status: `check_ledger`, `check_approval` (with fixture files), `acceptance` (offline) and `release_check` ran (repo); the `check_ledger` failure ran (sandbox); `acceptance --online` not run (no card diff to check).

## 9. CI workflows

All run on GitHub Actions. No workflow holds a Modal or provider secret. The only token is the default `GITHUB_TOKEN`. Actions are pinned by commit and gitleaks by checksum.

| Workflow (job) | Runs on | What it does |
|---|---|---|
| `gate` | pull request (any base); push to `main` | `make gate`. On a pull request: strict, `--history`, no relief. On a push to `main`: `--history --build-phase` |
| `acceptance` | pull request | `gates/acceptance.py --online`; posts or updates one PR comment headed `<!-- chipcast-acceptance diff_sha256=... -->`; fails when a mechanical criterion fails |
| `approval` | pull request; issue comment | Runs `check_approval.py` from the default branch and posts the commit status `approval` on the PR head: `success`, or `pending` ("waiting for /approve ..."). A comment starts the job only on a pull request and only if its body starts with `/approve`, or it is deleted or edited from such a comment (so a withdrawn approval resets the status). A plain issue comment starts no job; GitHub still lists one skipped run for it, because a trigger cannot filter on the comment text. The owner accepted those skipped runs on 20 Nov 2026: the job never starts, so no runner and no minutes are used |
| `ledger` | push to `ledger` | Checks out `ledger` and `main`; runs gitleaks 8.30.1 over the whole `ledger` history (main's `.gitleaks.toml`), then `main`'s `check_ledger.py` on the ledger checkout. The trigger reads the workflow of the pushed branch: after a change to `ledger.yml` on `main`, run `chipcast sync-workflow` once to copy it to `ledger` |
| `release` | push to `main` | `release_check.py`: creates the lightweight tag `v<version>` only when `CHANGELOG.md` has the heading `## <version>` |

See recent runs:
```bash
gh run list --limit 12
gh run list --workflow gate --limit 3
```
Expected: rows such as `completed  success  <commit subject>  gate  main  push  <id>  1m15s  <time>`. Open a failed run with `gh run view <id> --log-failed`.
Run status: `gh run list` ran (repo); `gh run view --log-failed` not run (no failing run today).

Status on 18 Nov 2026: `gate` and `release` are green on `main`; `ledger` ran once on the first ledger push and passed; `acceptance` and `approval` ran only on a throwaway pull request (#1, closed unmerged) and have not run on a real one.

## 10. Hooks

### 10.1 commit-msg
Purpose: strip attribution forms from a commit message. Install in each clone:
```bash
cp scripts/commit-msg.sh .git/hooks/commit-msg && chmod +x .git/hooks/commit-msg
```
It deletes a `Co-Authored-By:` trailer naming Claude or Anthropic, any `@anthropic.com` address, "Generated with Claude" lines and `claude.ai/` or `claude.com/` links. The bare words stay. After a commit check: `git log -1 --format='%an <%ae>%n%B'`.
Do not use `pre-commit install --hook-type commit-msg`: it overwrites this hook with its own shim.
Run status: ran (sandbox): a message with a trailer and a "Generated with" line was committed and both lines were gone.

### 10.2 pre-commit
```bash
uv run --frozen pre-commit install
```
Expected: `pre-commit installed at .git/hooks/pre-commit`. Hooks, all local, no download: refuse secret-looking file names (`.env*`, `*.pem`, `*.key`, `*.p12`, `.modal.toml`, `credentials*`), gitleaks 8.30.1 on staged changes, and `ruff check`. A refused `.env` prints `secret-looking file name is not allowed in a commit (see .gitignore)`.
Run status: ran (sandbox).

### 10.3 Commit identity
Set the identity inside the repository, never globally. Today only the maintainer identity `modimorph` (the noreply address in `pyproject.toml`) passes `check_attribution`. Check with `git log main --format='%an %cn' | sort -u`, which must print `modimorph modimorph`.
Run status: ran (repo).

## 11. Source scripts

### 11.1 `dedupe.py`
Purpose: compute the exact dedupe key (`id`) of a URL, and self-test the key rules. Ids are stored forever, so the rules are frozen.
```bash
uv run --frozen python .claude/skills/chipcast-reinforce/scripts/dedupe.py https://arxiv.org/abs/2405.05465v2 https://github.com/Microsoft/Vidur.git
uv run --frozen python .claude/skills/chipcast-reinforce/scripts/dedupe.py --self-test
```
`--help` prints the module docstring, so the usage line (`dedupe.py URL...  |  dedupe.py --self-test [--file F] [--threshold N]`) is the one in the file. Expected: `arxiv:2405.05465<TAB>https://arxiv.org/abs/2405.05465v2` and `gh:microsoft/vidur<TAB>...`. The self-test prints `golden vectors: 17, failures: 0`, `150 rows, exact-key duplicates: 0` and a list of 61 `same_idea_pairs` candidates (informational; nothing is dropped). No arguments exits 2. The script's own docstring says `KEY URL...`; the real usage is `URL...`.
Run status: ran (repo).

### 11.1a `reinforce.py` (the `/chipcast-reinforce` skill, steps 0-3)
Purpose: the exact parts of the research-intake skill (`.claude/skills/chipcast-reinforce/SKILL.md`): preflight, fingerprint, dedupe against the live `research/sources.jsonl`, rank and plan, and the run report. The model work (research, same-idea judge, scoring) is done by subagents that the SKILL.md describes. State lives in `runs/reinforce/state.json` (git-ignored).
```bash
R=.claude/skills/chipcast-reinforce/scripts/reinforce.py
uv run --frozen python $R preflight --dry-run        # clean main, git pull --ff-only, make gate, open reinforce PRs, pause file
uv run --frozen python $R fingerprint                # predictors, cards, suite; prints the query list
uv run --frozen python $R pairs --judge J.json       # the 61 same_idea_pairs with the judge's verdicts
uv run --frozen python $R dedupe --candidates C.json --judge J.json
uv run --frozen python $R plan --scores S.json
uv run --frozen python $R report --dry-run           # writes research/runs/<date>-<sha7>.md and .json
```
Expected: `preflight` prints a JSON object with `"ok": true`; `report` prints the two paths. A dry run writes nothing but the state file and `research/runs/`: no issue, no branch, no PR, no label, no line in `sources.jsonl` or `candidates.jsonl`. `preflight` refuses (exit 1) on a dirty tree, a branch other than `main`, a red `make gate`, or a failed `git pull`; with 3 or more open `reinforce` PRs, or an unreadable PR list, `max_adopt` is forced to 0. `research/PAUSE_REINFORCE` stops the run after step 2. `--skip-gate --gate-note TEXT` skips `make gate` and records the note in the report.
Candidate verdicts: `exact-dup` (same dedupe key, a `withdrawn` row counts), `idea-dup` (the judge said `same`), `possible_dup` (judge unsure, half rank), `needs-judge` (a neighbor at ratio 55 or more, or the text names a listed repo), `rejected-before`, `dropped-unopened`, `new`. Rank is `score x fit_now / effort_weight` (S 1, M 2, L 4).
Run status: ran (repo). The first dry run is `research/runs/2026-11-20-cbdabc8.md`: 6 candidates (2 not opened and dropped), 1 exact duplicate, 1 idea duplicate (a paper whose repository is already listed), 2 new, 2 issues it would open, 61 pairs judged (24 same, 4 unsure). Lanes run: 3 English web searches, 4 abstract pages, 1 repository lookup; the other lanes and the four other languages were not run. The judge and the scores came from Sonnet (the skill assigns scoring to Opus). Steps 4 to 9 of the skill are not scripted and have not run.

### 11.2 `render_sources_view.py`
Purpose: print `research/SOURCES.view.md` from `sources.jsonl` (the last line per `id` wins). The gate fails if the committed view differs.
```bash
uv run --frozen python scripts/render_sources_view.py > research/SOURCES.view.md
uv run --frozen python scripts/render_sources_view.py | diff - research/SOURCES.view.md && echo identical
```
Run status: ran (repo; the diff printed nothing).

### 11.3 `convert_sources.py`
Purpose: one-time converter from the archived markdown table to `sources.jsonl`. It refuses to overwrite.
```bash
uv run --frozen python scripts/convert_sources.py           # refusing to overwrite .../research/sources.jsonl (append-only), exit 1
uv run --frozen python scripts/convert_sources.py research/archive/FINAL-SOURCES-2026-11-17.md /tmp/conv.jsonl   # wrote 150 lines
cmp /tmp/conv.jsonl research/sources.jsonl && echo reproduced
```
Run status: ran (repo); the output file is byte-identical to `research/sources.jsonl`.

## 12. How to add things

After the tag `v0.1.0`, each of these goes through a pull request. Run `make gate` first. Add new test files; never edit an existing test.

### 12.1 A source row
Purpose: record a scored source in `research/sources.jsonl`. The file is append-only and event-style: a status change is a new line with the same `id`; the last line per `id` wins.
1. Get the id: `uv run --frozen python .claude/skills/chipcast-reinforce/scripts/dedupe.py <url>`. If the id is already in the file, do not add a duplicate; append a status line only.
2. Append one canonical line (fixed key order, from the schema class):
   ```bash
   uv run --frozen python - "arxiv:2999.12345" >> research/sources.jsonl <<'EOF'
   import sys
   from chipcast.schema import SourceRow
   print(SourceRow(id=sys.argv[1], score=70, summary="One sentence.", year=2026, label="paper",
                   language="English", link="https://arxiv.org/abs/2999.12345", status="seed",
                   added_date="2026-11-18", source_run="my-run").to_line())
   EOF
   ```
   `status` is one of `seed`, `adopted`, `superseded`, `withdrawn`.
3. Re-render the view: `uv run --frozen python scripts/render_sources_view.py > research/SOURCES.view.md`.
4. `uv run --frozen python gates/check_sources.py` must print `OK   check_sources` and `research/sources.jsonl: 151 lines` (one more than before).
Skipping step 3 gives `research/SOURCES.view.md is stale`.
Run status: ran (sandbox) with a made-up row that was discarded.

### 12.2 A hardware card
1. Copy a card in `cards/` to `cards/<chip>.yaml`. The file name must equal `chip`.
2. For every number: a `source` URL read from the vendor page, a `date` (the day you read it), `provenance: spec`, and a `note` that shows any derivation (for example "sparse value / 2"). Leave a field `null` when you read no source; never type a number from memory. Null fields carry no source or date.
3. `uv run --frozen chipcast card lint cards/<chip>.yaml`.
4. To measure it, add a route in `config/chips.yaml` (provider, arch, price with its source and date, `modal_gpu`, `expect_device`) and add the chip to `CHIP_TIER` in `src/chipcast/settle.py`. `settle.py` is a protected path, so this needs a reviewed change. The chip also needs an entry for its `arch` in the instruction-class table in `src/chipcast/predictors/preconditions.py` (also protected) for `eff_transfer` to ever predict it.
5. `chipcast predict --chip <chip>` must print `55 predictions, ...`.
Run status: steps 1 to 3 and 5 ran for the five existing cards; adding a sixth card was not run.

### 12.3 A workload
Suite v0 is generated. Do not edit `suites/v0.yaml` by hand.
1. Add the workload in `v0_workloads()` in `src/chipcast/workloads.py`. A new workload of an existing kind (`gemm`, `copy`, `gemv`, `attn_decode`, `launch`) needs a unique id and a `family` (the unit for the bootstrap). A new kind needs the `Kind` literal in `src/chipcast/schema.py`, an analytic cost in `workloads.analytic`, a bench implementation in `bench/`, and a row in the instruction-class table.
2. Regenerate: `uv run --frozen python -m chipcast.workloads suites/v0.yaml`. Expected: `wrote suites/v0.yaml (56 workloads)` (the count changes by your additions).
3. The bench keeps its own copy of the cost model, and a test checks it equals `chipcast.workloads.analytic` for every workload. Add the same formula to `bench/common.py`.
4. A changed suite changes every future freeze. Existing freezes keep their own prediction files.
Run status: regeneration ran (sandbox) and is byte-identical to the committed file; adding a workload was not run.

### 12.4 A predictor
1. Write a class with `name`, `tier` and `predict(ctx)` in `src/chipcast/predictors/`. It returns `(Estimate, None)` or `(None, Abstention)`. Start from `spec_roofline.py`.
2. `tier` is `candidate` for anything new. `baseline` is `spec_roofline`. `rough_prior` is `eff_transfer`. The schema refuses `rough_prior` as `default`, and `eff_transfer` only in slice. A promotion to `default` is a separate reviewed change. The plan requires 10% lower MdAPE than the default on at least 30 later held-out records; no code enforces that number yet.
3. Register the class in `PREDICTORS` in `src/chipcast/loop.py`. Today `loop.predict` refuses every predictor except `spec_roofline`; extend it for a predictor that needs a source measurement.
4. If you copy code from a project, add a header `Adapted from <name>@<commit>` that matches exactly one row in `UPSTREAMS.md` (role `adapted code`, license MIT, Apache-2.0, BSD-2-Clause or BSD-3-Clause, same commit), and add the upstream's notice to `NOTICE`. A project with no license file is `idea-only` and its code may not be copied.
5. Add a new test file. Run `make gate`; `replay` must stay flat for the reference predictor.
Run status: not run (no predictor was added); the steps come from the code and tests.

### 12.5 A provider
Add the provider string to `RENTED_PROVIDERS` in `src/chipcast/runner_gate.py` (`settle.RENTED` is the same set), then write the provider-time reader in `witness.py` (protected). Without a server-side start time, records settle with `order_witness: self` and fail go-bar item 1.
Run status: not run.

## 13. Troubleshooting

Each row comes from a real failure recorded in `DECISIONS.md`, or from a refusal reproduced for this document.

| Symptom | Cause | Fix |
|---|---|---|
| `gate.yml` fails at 0 s and no job starts | A step name held `: ` and the YAML did not parse (S11) | Quote the step name. `tests/test_workflows.py` now parses every workflow |
| `ledger.yml` never runs on a ledger push | A push trigger reads the workflow file of the pushed branch, and the orphan branch had none (S13) | Fixed: the CLI copies the file from `main` on the first ledger commit. If it is missing, check `git ls-tree origin/ledger .github/workflows` |
| `pc4090.sh` exits 98, "The string is missing the terminator" | Windows reads `\"` as an escaped quote, so a trailing backslash inside `powershell -Command "..."` broke the copy step (S13) | Fixed in `pc4090.sh` (no trailing backslash). Test: `tests/test_review_s13_ssh_quoting.py` |
| `pc4090.sh` exits 99, `net guard refused the run` | The phone-hotspot adapter is up, or it carries the default route (`HOTSPOT UP: abort` or `DEFAULT ROUTE IS HOTSPOT: abort`) | Disconnect the hotspot adapter and use the home link. Never measure over the hotspot |
| `gate refused the run` / `REFUSED: ... manifest or token missing` | The freeze id is wrong, the manifest is not on `origin/ledger`, or the token does not verify | `git fetch origin ledger`; check the id with `git ls-tree origin/ledger ledger/manifests/` |
| `check_attribution` fails on a path such as `.claude/skills/...` in a commit body | The first version matched the bare word (CI run on S14 failed) | Fixed on 18 Nov 2026: only real attribution forms fail. Update to current `main` |
| `freeze: the working tree is not clean; commit before you freeze` | Uncommitted tracked changes | Commit, push, run again |
| `freeze: HEAD ... is not on origin/main; push before you freeze` | A prediction must be reproducible from a pushed commit | The change must be merged to `main` first (issue, pull request, the maintainer's `/approve <head sha>`, merge). Before the tag `v0.1.0` the maintainer pushed to `main` directly |
| `freeze: no stamp, no freeze: network error ...` | The sigstore TSA is unreachable | Retry later. No freeze is created and the ledger worktree stays clean |
| A ledger commit is refused by a hook | The orphan `ledger` branch had no `.pre-commit-config.yaml`, and `*.pem` archives tripped the secret-file hook (S3-S5 review) | Fixed: the CLI writes the config on the first ledger commit, and archived chains are `*.crt` |
| `need gitleaks 8.30.1` or a secret gate failure with no finding | A missing or different gitleaks version fails closed | Install exactly v8.30.1 |
| `research/SOURCES.view.md is stale` | `sources.jsonl` changed and the view was not re-rendered | `uv run --frozen python scripts/render_sources_view.py > research/SOURCES.view.md` |
| `FAIL check_protected ... modified (protected path)` | The commit edits a path in `gates/protected_paths.txt` | During the build phase use `make gate-build` and log the relief in `DECISIONS.md`. After `v0.1.0` there is no relief |
| `check_diff_budget` fails: over 400 lines | Large diff outside `research/` | Split the change, or in the build phase use `make gate-build` |
| `settle`: `order` fails for a rented chip | No usable provider record, the app name does not carry `chipcast-<16 hex of the manifest sha256>`, or the record is not stamped | Run `settle` right after the app stops. See `witness.app_name_for_manifest` |
| A record settles `ok` but is missing from the report | The report excludes records that are not held out, were `precondition_violated`, were order-`self` on a rented chip, or repeat an already scored prediction. The report lists the counts under "Excluded records" | Read that section. Repeat runs belong in a provider-variance table, never in n |
| `ots upgrade` ends with `Failed! Timestamp not complete` | The proof is pending until Bitcoin confirms it (hours) | Wait and try again. Not an error |
| `modal app list` shows no app after a run | The retention of a stopped app is not verified | Run `settle` immediately after the run |
| A launch asked for an H100 and got an H200 | Modal may upgrade `H100` to `H200` at the same price | `config/chips.yaml` uses `H100!`, and the container checks the device name |
| `launch` exits 4 `modal is not importable here` | `modal` is not a project dependency. Nothing was booked: the import is checked before the run is appended to `runs.jsonl` | Run with `uv run --with modal==<version> ...` (the install decision is open, issue 2) |
| `ModuleNotFoundError: No module named 'torch'` | A real bench run on a machine without torch | Run on the GPU machine. Use `--dry-run` elsewhere |
| A long WSL job dies with the SSH session | Windows ends WSL when the last `wsl.exe` exits | Start the run under `nohup` |
| `FileNotFoundError ... cards/<name>.yaml` | The `chipcast` command was run outside the repository root, or the chip name has no card | `cd` to the repository root; check `ls cards/` |

## 14. Known broken or rough

Found while writing this document (18 Nov 2026). Items 1 to 6 are closed (issues 17, 7 and 33, 20 Nov 2026); the rest are open. Each open one is a candidate issue after `v0.1.0`.

1. (Closed 20 Nov 2026: an expected failure prints `error: <reason>`, exit 1.) `gates/check_ledger.py` still raises a `KeyError` traceback, and fails, on a settled row that lacks `freeze_id`; the gate fails either way.
2. (Closed 20 Nov 2026: `modal_app.py --launch --yes-spend` checks the `modal` import before it books the run.)
3. (Closed 20 Nov 2026: `chipcast ots-upgrade` stores upgraded proofs and `check_ledger` reads them.) `ots verify` against a Bitcoin block still needs a node or the network and was not run.
4. (Closed 20 Nov 2026: `chipcast score`, `chipcast spend` and `chipcast verify` exist.)
5. (Closed 20 Nov 2026: `settle.RENTED` is `runner_gate.RENTED_PROVIDERS`.)
6. (Closed 20 Nov 2026: the `dedupe.py` usage line and `--help` read `URL...`.)
7. `wave_scaling` and `eff_transfer` can freeze for a chip other than the 4090 (issue 2); a `calibrated` prediction mode and a predictor that reads the measured card fields do not exist.
8. `.github/PULL_REQUEST_TEMPLATE.md` does not exist. (`CHANGELOG.md` exists since 20 Nov 2026. Its first heading is `## v0.1.0 (2026-11-20)`, not `## 0.1.0`, so that `release.yml` did not tag by itself; the tag was made by hand. From `0.1.1` on, a version change adds `## <version>` and `release.yml` creates the tag.)
9. The reaper is not built (section 7). The monthly view exists: `chipcast spend`.

## 15. After v0.1.0: how a change lands

The tag `v0.1.0` (20 Nov 2026) ended the build phase. Nobody pushes to `main` any more. The guard hook blocks a push to `main` in agent sessions (it asks `git ls-remote --tags origin v0.1.0`; it also blocks when `origin` cannot be reached). GitHub branch protection is not available on this plan, so the hook, the gates and the review are the only enforcement.

1. **Issue.** One issue per topic, with a checklist. A new finding is a checklist line in the matching issue.
2. **Pull request.** Branch from `main`, run `make gate` (strict: build-phase relief is off after the tag, `make gate-build` does nothing), open a draft PR as `modimorph`. CI runs `gate` and `acceptance`; `acceptance` builds the criteria from the diff.
3. **Approval.** The maintainer reads the diff and posts a comment on the PR whose body is exactly `/approve <head sha>` (the current head commit). `approval.yml` runs `gates/check_approval.py` and sets the commit status `approval`. A push after the approval changes the head, so the approval no longer matches.
4. **Merge.** Only the maintainer merges. Agents never run `gh pr review`, `gh pr merge` or post `/approve`; the hook blocks them.
5. **Version.** A merge that changes the version carries a `CHANGELOG.md` heading `## <version> (<date>)` and a bumped `pyproject.toml`. `release.yml` then creates the tag `v<version>` with the default token (`gates/release_check.py` decides). The bump must equal the one `version.py` computes from the diff.

Run status: not run (the first pull request after the tag has not been opened).

### 15.1 Owner exception: a protected change you approve

`check_protected` and `check_diff_budget` fail any PR that edits a protected path or changes more than 400 lines. When you want such a PR anyway, you grant an exception for its exact head commit.

1. **The PR declares it.** The agent puts one block in the PR body: each protected path on its own line, and the counted lines (`make gate` prints both):

   ````
   ```protected-exception
   src/chipcast/settle.py
   tests/test_settle.py
   lines: 512
   ```
   ````
2. **You read the diff and post one comment** (the full 40-character head sha, nothing else in the body; a new comment, not an edit):

   ```
   /approve-protected <head sha>
   ```
3. **CI turns green.** `approval.yml` posts the status `owner-exception` (`waived for <sha>: N files, M lines: ...`) and re-runs `gate`. The `gate` log lists every waived file. If the re-run does not start, open the `gate` run of that commit and click "Re-run all jobs".
4. **You approve and merge as usual:** `/approve <head sha>`, then merge. The two commands are separate: `/approve` never waives protection, and `/approve-protected` is not an approval.

Rules:
- A push changes the head sha. The old grant no longer counts; post a new one for the new sha.
- Editing or deleting the comment withdraws the grant (`gate` re-runs and turns red).
- The declaration must match the diff exactly (paths and line count). Otherwise the status is `failure`.
- Never waived, even with your comment: every other gate (tests, ruff, attribution, secrets, trust pin, sources, README table, replay, acceptance, approval, ledger), a second new dependency, any change under `gates/` or `.github/`, the `Makefile`, `.gitleaks.toml`, `research/sources.jsonl`, and deleting or renaming an existing test. Such a PR stays red; you merge it only as a declared red merge (as PR #44).
- Waived files are named in the status and the log, so you see each one.

Run status: unit tests only (`tests/test_owner_exception.py`); the CI path runs for the first time on the first PR after this rule is on `main`.

