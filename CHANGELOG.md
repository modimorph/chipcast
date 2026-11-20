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
