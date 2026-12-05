# chipcast

[![gate](https://github.com/modimorph/chipcast/actions/workflows/gate.yml/badge.svg?branch=main)](https://github.com/modimorph/chipcast/actions/workflows/gate.yml)

chipcast is a predicted-vs-measured platform for AI chips. It writes a prediction for an LLM-inference workload on a chip, stamps it with a clock the author does not control, measures the same workload on the real chip, and scores the error with intervals. The goal is an open record of how wrong performance models are on chips their authors did not tune for.

**Status:** version 0.42.1 (5 Dec 2026; the build phase ended with tag `v0.1.0` on 20 Nov 2026), private repository (`modimorph/chipcast`). Two chips are measured: the own RTX 4090 (tier T0, calibration data) and one rented H100 SXM on Modal (tier T1, one chip). Offload kinds, wrapped predictors (llmfit, offload referee) and opt-in CUDA-graph timing: [docs/OFFLOAD-AND-TIMING.md](docs/OFFLOAD-AND-TIMING.md). There is no headline accuracy claim: go-bar item 1 prints FAIL (see Current results and the known limits in [CHANGELOG.md](CHANGELOG.md)). See [docs/PLAN-STATUS.md](docs/PLAN-STATUS.md).

## How it works

```mermaid
flowchart LR
  A["predict<br/>cards + suite + predictor"] --> B["freeze<br/>manifest + RFC 3161 + OpenTimestamps<br/>push to the ledger branch"]
  B --> C["measure<br/>RTX 4090 or a rented chip<br/>the runner checks the freeze first"]
  C --> D["settle<br/>hashes, stamps, order,<br/>held-out status"]
  D --> E["score<br/>n, 95% interval,<br/>INSUFFICIENT rule"]
  E -. "calibrates the next freeze only" .-> A
```

1. **Predict.** A predictor reads a hardware card (`cards/`) and a suite (`suites/`). It writes a point estimate and an 80% interval per workload, or it abstains and says why.
2. **Freeze.** The predictions go into a manifest. The manifest gets an RFC 3161 token and an OpenTimestamps proof, then goes to the `ledger` branch.
3. **Measure.** A runner refuses to start unless the freeze token verifies and the manifest is on `origin/ledger`. It times each workload with CUDA events.
4. **Settle.** `settle` checks hashes, stamps, order in time and held-out status. It writes one settlement per prediction.
5. **Score.** `report` computes error per cell with n and a 95% interval. A cell with too little data prints `INSUFFICIENT`.

More diagrams: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

Needs `uv`, `git` and Python 3.12 (uv fetches it). `make gate` also needs `gitleaks` 8.30.1 on `PATH`. Access to the private repository is required to clone it.

```bash
git clone https://github.com/modimorph/chipcast.git && cd chipcast
uv sync --frozen
uv run --frozen chipcast card lint                         # 5 of 5 cards pass
uv run --frozen chipcast predict --chip rtx4090            # dry run, writes nothing
uv run --frozen chipcast score                           # the report on screen, writes nothing
uv run --frozen chipcast spend                           # month spend and room under the caps, read only
uv run --frozen chipcast readme-table                    # the README results table equals the ledger report
make -n predict CHIP=h100_sxm SUITE=v0                   # prints the CLI call; make also has freeze, settle, report, bench-modal
uv run --frozen python bench/run_suite.py --dry-run | wc -l  # 56 workloads, no GPU, no torch
uv run --frozen python runners/modal_app.py --dry-run --chip h100_sxm  # plan only, no Modal call
make gate                                                  # ruff, pytest, 8 gates; about 6 minutes (5:44 measured on an Apple M2 Pro laptop)
```

Run every `chipcast` command from the repository root. No GPU, model download or Modal account is needed for any command in the block above. The commands that write to the ledger (`freeze`, `store-run`, `settle`, `report`, `ots-upgrade`, `ots-stamp`, `sync-workflow`) call the sigstore timestamp service or other services and push to `origin/ledger`. `score`, `spend` and `verify` only read. An expected failure prints one line, `error: <reason>`, and exits 1. Read [docs/HOW-TO-USE.md](docs/HOW-TO-USE.md) before you run the writing commands.

## Repository layout

| Path | What it holds |
|---|---|
| `src/chipcast/` | The library and the `chipcast` command: schema, witness, ledger, freeze, settle, score, report, spend, predictors |
| `bench/` | The bench kit. Same code on every chip. Needs torch and a GPU for a real run |
| `runners/` | `pc4090.sh` (own RTX 4090 over SSH and WSL) and `modal_app.py` (rented chips on Modal) |
| `gates/` | The checks that `make gate` and CI run. `protected_paths.txt` lists the files a commit may not change |
| `cards/` | One hardware card per chip, with a source and a date on every number |
| `suites/` | Suite v0: 56 workloads, generated from `src/chipcast/workloads.py` |
| `config/` | `chips.yaml` (chip to provider, arch, price), `budget.yaml` (spend caps) and `spend_ok.txt` (absent until the owner writes it: the run ids that may pass the 80% month alert; protected) |
| `research/` | `sources.jsonl` (150 scored sources, append-only), `SOURCES.view.md` (generated), `archive/` |
| `scripts/` | `convert_sources.py`, `render_sources_view.py`, `commit-msg.sh` |
| `docs/` | The documents listed at the end of this file |
| `tests/` | The test suite. Add new files; never edit an existing test |
| `.github/` | Workflows: `gate`, `acceptance`, `approval`, `ledger`, `release` |
| `UPSTREAMS.md`, `NOTICE` | Every upstream project we use, adapt or read, with license and pinned ref |
| `DECISIONS.md` | Dated decisions, probe results, bugs found and how they were fixed |
| `.claude/`, `CLAUDE.md` | Tool configuration and the commit-time guard hook. Rules for automated tooling live in `CLAUDE.md` only |
| `runs/`, `.ledger/` | Git-ignored. Raw bench output of a run, and the local worktree of the `ledger` branch |

## Branches

| Branch | Holds | How it changes |
|---|---|---|
| `main` | Code, config, cards, gates, research, docs | Since the tag `v0.1.0` (20 Nov 2026): issue, pull request, the maintainer's `/approve <head sha>` comment, merge, version. Before the tag the maintainer pushed straight to `main` |
| `ledger` | `ledger/**` (predictions, manifests, stamps, measurements, settlements) and `reports/**`. It has no history in common with `main` | Only the `chipcast` commands append to it, with fast-forward pushes. Nobody edits it by hand. Force-push and deletion are forbidden by rule |

GitHub branch protection is not available on this private repository (HTTP 403 on 17 Nov 2026). The rules above are enforced by gates, workflows and a local hook, not by the platform.

## Integrity model

- The clock is outside the author's control. Each freeze manifest gets an RFC 3161 token from `timestamp.sigstore.dev` (required) and an OpenTimestamps proof (a second witness, anchored in Bitcoin after some hours).
- A stamp proves only that the manifest bytes existed by time T. It does not prove that the run used those values. It does not prove that no other prediction was stamped privately and dropped. It does not prove that the author never measured that chip in an earlier, unlogged rental.
- For a rented chip, the start time comes from the provider's server-side job record, stored raw and stamped. The own RTX 4090 has no outside witness: its records say `order_witness: self`, belong to tier T0, and are calibration data.
- The reports say "frozen before this run", never "blind to the chip". Git history is bookkeeping, not proof of time.
- Every freeze must be settled or reported as unsettled, so nobody drops a freeze silently.

## Current results

Rule: no accuracy number appears here unless the ledger produced it. Upstream papers' numbers are labeled "self-reported" in `UPSTREAMS.md` and never shown here.

**Headline: none.** One target chip, the H100, has been measured and scored (tier T1, one chip, intervals over workloads). Go-bar item 1 still FAILS: the first H100 run settled with `order_witness: self` (a launch bug, DECISIONS.md "Issue #2 S15") and its 110 rows stay on the ledger, so the report counts 110 target records without a provider proof. The second run is provider-witnessed and is the scored one.

Residual risk of the order proof: the provider time shows that a Modal app with the frozen name started after the freeze, but Modal signs nothing, so a dishonest author could start an empty app with that name and run the real job elsewhere first. Go-bar item 1 depends on that order proof, and every report prints this sentence.

Settled data: two RTX 4090 loops, both calibration data for tier T0 with order witness `self`: freeze `v0.rtx4090.20261117T214513`, run `rtx4090-20261118a` (55 predictions, 55 `ok`, held out) and freeze `v0.rtx4090.20261120T150226`, run `rtx4090-20261120a` (55 predictions, 55 `ok`, not held out: every workload was measured before that freeze; the GPU was shared with an idle 4B llama-server). The T0 rows count the first loop only: the second loop's 55 records are repeat runs, not held out, listed in the report's section "Repeat runs, not held out (not in n)" and never in n (report `v0.3-rtx4090` supersedes `v0.2-rtx4090`, which pooled both loops). Also the H100 freeze `v0.h100_sxm.20261120T125411` (110 predictions: `spec_roofline` and `wave_scaling`; `eff_transfer` abstained on all 56 workloads). Two H100 runs were measured under that freeze: `h100-20261120a` (self-witnessed, not scored) and `h100-20261120b` (provider-witnessed, scored, 110 `ok`). The table below is generated from `reports/v0.3-rtx4090.json` on the `ledger` branch (commit `9061859`) by `chipcast readme-table --write`. A hand edit fails `chipcast readme-table` and the `check_readme_table` gate.

<!-- results-table:start report=v0.3-rtx4090 ledger=906185996857819a54f9aa5d07ec224785ed7c0e -->

| tier | predictor | mode | class | kind | instr_match | n | families | MdAPE [95% interval] | P90 |
|---|---|---|---|---|---|---|---|---|---|
| T0 | spec_roofline | zero_shot | transferable | all | same | 44 | 13 | 11.5% [9.0%, 16.3%] | 63.6% |
| T0 | spec_roofline | zero_shot | transferable | copy | same | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | |
| T0 | spec_roofline | zero_shot | transferable | gemm | same | 41 | 12 | 13.5% [10.6%, 16.5%] | 64.5% |
| T0 | spec_roofline | zero_shot | transferable | all | unknown | 11 | 7 | INSUFFICIENT (n=11, families=7), do not trust | |
| T0 | spec_roofline | zero_shot | transferable | attn_decode | unknown | 6 | 2 | INSUFFICIENT (n=6, families=2), do not trust | |
| T0 | spec_roofline | zero_shot | transferable | gemv | unknown | 5 | 5 | INSUFFICIENT (n=5, families=5), do not trust | |
| T1 | wave_scaling | zero_shot | transferable | all | differs | 41 | 12 | 29.1% [16.5%, 44.6%] | 61.9% |
| T1 | wave_scaling | zero_shot | transferable | gemm | differs | 41 | 12 | 29.1% [16.5%, 44.6%] | 61.9% |
| T1 | spec_roofline | zero_shot | transferable | all | same | 44 | 13 | 31.6% [22.6%, 51.9%] | 87.0% |
| T1 | wave_scaling | zero_shot | transferable | all | same | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | |
| T1 | spec_roofline | zero_shot | transferable | copy | same | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | |
| T1 | wave_scaling | zero_shot | transferable | copy | same | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | |
| T1 | spec_roofline | zero_shot | transferable | gemm | same | 41 | 12 | 34.3% [25.7%, 55.2%] | 87.6% |
| T1 | spec_roofline | zero_shot | transferable | all | unknown | 11 | 7 | INSUFFICIENT (n=11, families=7), do not trust | |
| T1 | wave_scaling | zero_shot | transferable | all | unknown | 11 | 7 | INSUFFICIENT (n=11, families=7), do not trust | |
| T1 | spec_roofline | zero_shot | transferable | attn_decode | unknown | 6 | 2 | INSUFFICIENT (n=6, families=2), do not trust | |
| T1 | wave_scaling | zero_shot | transferable | attn_decode | unknown | 6 | 2 | INSUFFICIENT (n=6, families=2), do not trust | |
| T1 | spec_roofline | zero_shot | transferable | gemv | unknown | 5 | 5 | INSUFFICIENT (n=5, families=5), do not trust | |
| T1 | wave_scaling | zero_shot | transferable | gemv | unknown | 5 | 5 | INSUFFICIENT (n=5, families=5), do not trust | |

<!-- results-table:end -->

- **INSUFFICIENT rule:** a cell with n < 30 records or fewer than 5 workload families prints `INSUFFICIENT (n=..., families=...), do not trust`. It never prints a bare percentage. It never enters this README or a go-bar check.
- The intervals are over workloads on one chip. They are not intervals over chips.
- The table above shows every scored cell of the report; cells with n < 30 or fewer than 5 families read INSUFFICIENT. The full report, with coverage, rank accuracy and bias, is on the `ledger` branch: `git show origin/ledger:reports/v0.1-h100.md`.
- `eff_transfer`, the rough-prior predictor, never appears in a tier table. It has made no in-slice prediction yet.
- Offload results on the RTX 4090 (5 Dec 2026), outside this table: the pre-registered blind-grid cell `oref_offload` `moe_offload_decode` FAILS its bar (MdAPE 22.49%, n 30, bar at most 20%); the H1 grid bar is MET (13.88%, n 84, 12 families). Details and sources: [docs/OFFLOAD-AND-TIMING.md](docs/OFFLOAD-AND-TIMING.md) section 5.

## Contributing

- The build phase is over (tag `v0.1.0`, 20 Nov 2026). Nobody pushes to `main` any more: the local guard hook blocks it for agent sessions, and the gates and the review flow cover the rest (GitHub branch protection is not available on this plan).
- The flow for every change: open an issue, open a draft pull request, wait for CI (`gate`, `acceptance`), get an independent review, then the maintainer approves with a comment `/approve <head sha>` on the current head commit and merges. A merge that changes the version adds a `CHANGELOG.md` heading `## <version>`; `release.yml` then creates the tag. The flow is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), the open work in the issues (lines carried to v0.1.1 are listed in [CHANGELOG.md](CHANGELOG.md)).
- **Every pull request needs a version bump, even a docs-only one.** The `acceptance` check fails with `version <old> -> <new> is ... computed bump is <level>` when `pyproject.toml` keeps the old version, and with `CHANGELOG.md has no heading '## <new>'` when the heading is missing. For a docs-only change: raise the patch number in `pyproject.toml`, add a `## <new> (<date>)` heading with one short paragraph to `CHANGELOG.md` (newest last, as in the file), then run `uv lock --offline` so `uv.lock` carries the same version. Check with `git diff --stat`: `pyproject.toml`, `CHANGELOG.md` and `uv.lock` all change. Without the lock step every `uv run` prints `Uninstalled 1 package` and `Installed 1 package`. Code changes may need a minor bump: `acceptance` prints the computed level.
- Run `make gate` before every commit. Never edit an existing test and never weaken a gate. Files listed in `gates/protected_paths.txt` change only through a reviewed change.
- **One author only** (owner decision of 20 Nov 2026). `gates/check_attribution.py` and `gates/check_approval.py` accept only the identity `modimorph` as author, committer and approver, so nobody else can contribute. The day a second person is named, a list of authors and approvers goes into a config file on `main`, changed only by an owner pull request (a second approver also shrinks the risk that anyone holding the `modimorph` credentials approves alone). See `DECISIONS.md`, "v0.1.1 owner decisions".
- **Visibility.** The repository stays private. Local folder names stay in tracked files until the go/no-go (about 16 Feb 2027); only then does the owner choose to keep them, reword them, or publish a clean snapshot. No paid GitHub plan is bought for branch protection. See `DECISIONS.md`, "v0.1.1 owner decisions".
- How to add a card, a workload, a predictor or a source row: [docs/HOW-TO-USE.md](docs/HOW-TO-USE.md).

## License

Apache-2.0. See `LICENSE`. Upstream copyright notices are in `NOTICE`. Licenses and pinned refs of every upstream are in `UPSTREAMS.md`.

## Documents

- [docs/HOW-TO-USE.md](docs/HOW-TO-USE.md): every tool, step by step, with troubleshooting
- [CHANGELOG.md](CHANGELOG.md): every version from 0.1.0, its results and its known limits
- [docs/OFFLOAD-AND-TIMING.md](docs/OFFLOAD-AND-TIMING.md): offload kinds, wrapped predictors, host_link, graph and hybrid timing, and the 5 Dec 2026 4090 results
- [docs/PLAN-STATUS.md](docs/PLAN-STATUS.md): the repository against the plan, the go/no-go bar and the risks
- [docs/IDEAS.md](docs/IDEAS.md): what can be built next, and what the evidence says
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): diagrams of the data flow, branches, trust chain and pull request flow
- [docs/upstream-reading.md](docs/upstream-reading.md): notes on the upstream code we read
- [DECISIONS.md](DECISIONS.md): the decision log
