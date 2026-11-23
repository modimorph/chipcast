# Architecture

Diagrams with short captions. Commands are in [HOW-TO-USE.md](HOW-TO-USE.md). Status is in [PLAN-STATUS.md](PLAN-STATUS.md). The diagrams show the code at the commit that this file was written against. A box marked "not built" does not exist yet.

## 1. Data flow

Inputs sit on `main`. Everything the loop produces goes to the `ledger` branch. The runner reads the ledger before it measures.

```mermaid
flowchart TD
  subgraph MAIN["main branch (reviewed code and config)"]
    CARDS["cards/*.yaml<br/>datasheet numbers + sources"]
    SUITE["suites/v0.yaml<br/>56 workloads"]
    PRED["src/chipcast/predictors<br/>spec_roofline, wave_scaling, eff_transfer"]
    CFG["config/chips.yaml + budget.yaml"]
    BENCH["bench/run_suite.py"]
  end
  subgraph LEDGER["ledger branch (written by the CLI only)"]
    PF["predictions/ + manifests/<br/>+ .tsr + .ots"]
    ABS["abstentions.jsonl"]
    MEAS["measurements/chip/run.jsonl<br/>+ .tsr + .ots"]
    WIT["witness/provider/run.json + .tsr<br/>witness/tsa-chain/*.crt"]
    SET["settled.jsonl"]
    RUNS["runs.jsonl + spend.jsonl"]
    REP["reports/name.md + .json"]
  end
  CARDS --> PRED
  SUITE --> PRED
  PRED -->|"chipcast freeze"| PF
  PRED -->|"abstain"| ABS
  PF -->|"runner_gate check"| GATE{"token verifies and<br/>manifest on origin/ledger?"}
  CFG --> GATE
  GATE -->|"no"| REFUSE["run refused"]
  GATE -->|"yes, own machine"| R4["runners/pc4090.sh<br/>PC, WSL, RTX 4090"]
  GATE -->|"yes, rented chip"| RM["runners/modal_app.py<br/>spend gate first"]
  RM --> RUNS
  BENCH --> R4
  BENCH --> RM
  R4 -->|"measurements.jsonl"| SR["chipcast store-run<br/>stamp, then store"]
  RM -->|"measurements.jsonl"| SR
  SR --> MEAS
  MEAS --> ST["chipcast settle"]
  PF --> ST
  WIT --> ST
  ST --> SET
  SET --> SC["chipcast report<br/>score cells"]
  SC --> REP
  SET -. "calibrates the NEXT freeze only" .-> PRED
```

Caption: a measurement may calibrate only a freeze made after it. A rented run appends to `runs.jsonl` before it starts, so the spend gate and the reaper (not built) know about it. The launch path checks, in order: the freeze gate, the spend gate (`spend.check`: a question that names the chip, the caps, the v0.1 cap; the 80% month alert stops unless the owner lists the run id in `config/spend_ok.txt`), that `modal` imports, and only then books the run. `chipcast spend` and `chipcast score` read the same ledger and write nothing.

## 2. Branch model

`main` and `ledger` share no history. Each has its own rules.

```mermaid
flowchart LR
  subgraph M["main"]
    M1["code, config, cards,<br/>gates, research, docs"]
  end
  subgraph L["ledger (orphan branch)"]
    L1["ledger/** and reports/**"]
    L2[".github/workflows/ledger.yml<br/>.gitleaks.toml<br/>.pre-commit-config.yaml"]
  end
  DEV["maintainer"] -->|"build phase: push<br/>after v0.1.0: reviewed PR"| M
  CLI["chipcast freeze, store-run,<br/>settle, report, abstentions"] -->|"fast-forward push<br/>no force, no delete"| L
  M -->|"gate.yml: make gate"| CIG["CI gate"]
  L -->|"ledger.yml: check_ledger.py<br/>with the code of main"| CIL["CI ledger check"]
  WT[".ledger/ worktree<br/>git-ignored, local"] -.- L
  M -->|"release.yml"| TAG["tag v0.1.0 and later"]
```

Caption: the CLI opens `ledger` through a git worktree at `.ledger/`, so it can never commit on `main`. `ledger.yml` sits on the `ledger` branch only as a trigger: a push trigger reads the workflow file of the pushed branch. It checks out `main` and runs `main`'s `check_ledger.py`. `.gitleaks.toml` and `.pre-commit-config.yaml` are copied to `ledger` on the first CLI commit so the repository's git hooks work there. `chipcast sync-workflow` copies a changed `ledger.yml` from `main` to `ledger`. `ledger.yml` runs gitleaks over the whole ledger history, then `check_ledger.py`. `chipcast verify` runs the same `check_ledger.py` on the local `.ledger/` checkout.

## 3. Trust and witness chain

What each clock proves, and where the order check gets its two times.

```mermaid
flowchart TD
  MF["freeze manifest<br/>sha256 of its canonical bytes"] --> TSA1["RFC 3161 token from<br/>timestamp.sigstore.dev"]
  MF --> OTS1["OpenTimestamps proof<br/>pending, then Bitcoin-confirmed"]
  PIN["pinned in code:<br/>root fingerprint + leaf subjects"] --> VER["tsa_verify"]
  TSA1 --> VER
  VER --> TF["t_freeze_tsa"]
  MEASURE["measurement file<br/>exact bytes, hash only leaves the machine"] --> TSA2["RFC 3161 token"]
  TSA2 --> TE["t_end_tsa"]
  JOB["provider job record<br/>modal app list --json: created_at + description"] --> RAW["stored raw, then stamped"]
  RAW --> TS["t_start_provider"]
  BIND["app name chipcast-first 16 hex of the manifest sha256"] --> JOB
  TF --> ORDER{"order check<br/>rented chip"}
  TS --> ORDER
  TE --> ORDER
  ORDER -->|"t_freeze_tsa + 60 s before t_start_provider,<br/>and t_start_provider not after t_end_tsa"| PROV["order_witness: provider"]
  OWN["pc4090 on rtx4090"] --> SELF["order_witness: self<br/>tier T0, calibration only"]
  GIT["git ancestry of the manifest commit"] --> BK["bookkeeping_ancestry<br/>recorded, never evidence of time"]
```

Caption: `chipcast ots-upgrade` replaces a pending `.ots` file with its Bitcoin-confirmed upgrade and stores it on `ledger`; `check_ledger` reads each proof (pending or confirmed) from the file and fails a proof that does not commit to its manifest. A stamp proves that bytes existed by a time. It does not prove that the run used them. The 60 s absorbs clock skew between the TSA and the provider. Modal signs nothing, so a record with `order_witness: provider` is weaker than the label sounds: the app name binding only shows that the cited job was made for this manifest. See risks R13 and R16 in [PLAN-STATUS.md](PLAN-STATUS.md). The Modal path has never run against a real app.

## 4. Settle checks

`settle` runs six named checks per prediction. `ok` is the AND of all six.

```mermaid
flowchart LR
  P["prediction + manifest + measurement"] --> C1["1 prediction_hashes<br/>files match manifest,<br/>abstention rows match"]
  C1 --> C2["2 manifest_tsa<br/>token verifies, freeze_id time<br/>within 300 s of it"]
  C2 --> C3["3 order<br/>provider time, or self for the 4090"]
  C3 --> C4["4 measurement_tsa<br/>end token verifies,<br/>freeze before end"]
  C4 --> C5["5 workload_env<br/>ids, env, no anomaly,<br/>held_out computed"]
  C5 --> C6["6 bookkeeping_ancestry<br/>manifest commit is on origin/ledger"]
  C6 --> S["settlement line<br/>ok, tier, order_witness, held_out"]
```

Caption: `check_ledger` (the `ledger.yml` job, `chipcast verify`) re-runs checks 1 to 5 from the stored files only and fails a settlement whose `ok` differs from its own result. Check 6 compares with `origin/ledger`, which a checkout does not have, so it and every network call are skipped there and printed as skipped.

## 5. Pull request flow after v0.1.0

This flow starts when the tag `v0.1.0` exists on `origin`. Until then the maintainer pushes straight to `main`. Platform branch protection is unavailable on the current plan, so the approval gate is a status check plus a comment convention, not a platform rule.

```mermaid
flowchart TD
  I["issue<br/>search for a duplicate first"] --> D["draft PR from a branch<br/>version bump and CHANGELOG entry"]
  D --> G["gate.yml<br/>make gate, strict, no build-phase relief"]
  D --> A["acceptance.yml<br/>criteria generated from the diff only<br/>one PR comment per diff hash"]
  D --> AP["approval.yml<br/>status approval: pending"]
  G --> R["independent review<br/>by someone who did not write the change"]
  A --> R
  R -->|"changes needed"| D
  R -->|"ok"| RDY["mark ready for review"]
  RDY --> APR["maintainer comments<br/>/approve full-40-hex-head-sha"]
  APR --> AP2["approval status: success<br/>for that head sha only"]
  AP2 --> MG["maintainer squash-merges"]
  MG --> REL["release.yml<br/>reads pyproject version,<br/>needs CHANGELOG heading,<br/>creates tag vX.Y.Z"]
  D -->|"new push changes the head sha"| STALE["old approval no longer matches"]
```

Caption: `approval.yml` runs on every pull request event, and on a comment only when the comment is on a pull request and its body starts with `/approve` (or it is a deleted or edited `/approve` comment, so a withdrawn approval resets the status). `check_approval.py` passes only for a comment by the login `modimorph` whose body is exactly `/approve <40 hex head sha>`. A new push changes the sha, so old approvals die. Nothing in the repository merges a pull request automatically. The independent-review step and the automated research workflow that would open issues and draft pull requests (`/chipcast-reinforce`) are planned, not built. `.github/PULL_REQUEST_TEMPLATE.md` and `CHANGELOG.md` do not exist yet.

## 6. Owner exception for protected paths (20 Nov 2026)

A pull request that edits a protected path, or changes more than 400 lines, goes green only with the owner's comment `/approve-protected <head sha>`. The rule is judged by the default branch's code, never by the PR's.

```mermaid
flowchart TD
  PR["PR head sha S<br/>body declares paths + lines"] --> GY["gate.yml (pull_request)"]
  GY --> MC["git archive origin/main gates<br/>into RUNNER_TEMP"]
  MC --> CE["main's check_exception.py<br/>reads the PR tree as data"]
  CE -->|"no protected change"| MG1["make gate (all gates)"]
  CE -->|"findings, no grant"| RED["gate red<br/>(pending)"]
  CE -->|"un-waivable path,<br/>2nd dependency,<br/>declaration differs"| RED2["gate red<br/>(failure)"]
  CE -->|"valid grant for S"| MG2["make gate --owner-waived<br/>skips only check_protected<br/>and check_diff_budget"]
  Z["the owner comments<br/>/approve-protected S"] --> AY["approval.yml (issue_comment,<br/>default branch workflow)"]
  AY --> ST["status owner-exception on S<br/>waived N files, M lines"]
  AY --> RR["re-run gate run of S"]
  RR --> GY
  PUSH["new push: sha S2"] --> GY2["fresh gate run for S2<br/>grant for S does not match"]
  ED["comment edited or deleted"] --> AY
```

Caption: `check_exception.py` passes when nothing needs a waiver, or when an unedited comment by `modimorph` has the exact body `/approve-protected <head sha>`, the PR body's `protected-exception` block names exactly the protected paths and the line count, and no finding is un-waivable (`gates/`, `.github/`, `Makefile`, `.gitleaks.toml`, `research/sources.jsonl`, a deleted or renamed test, a second new dependency). Every other gate always runs. Statuses and check runs belong to one sha, so a push never inherits a green. Residual: on `pull_request` events GitHub runs the PR's own workflow files, so a PR that edits `.github/` can post any status; such a PR is never waivable and is read by the owner. See `DECISIONS.md` "Owner exception".

