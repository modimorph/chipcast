# Errata for `SIM-PLATFORM-PLAN-V3.md` (20 Nov 2026)

The build made these choices. Where v3 (or v2, which v3 keeps) says otherwise, this list wins.
Each line names the `DECISIONS.md` heading that records the choice. The test
`tests/test_issue33_errata.py` checks that every named heading exists.

- The `ledger` branch root also holds `.pre-commit-config.yaml`, `.gitleaks.toml` and `.github/workflows/ledger.yml`. v3 section 4.1 lists only `ledger/**` and `reports/**`. DECISIONS.md: "P1-5: ledger commits with the repo's hooks"; "S13: first 4090 loop, glue code".
- A freeze settled against several runs keeps one record per prediction in the score, not one per run. Repeat runs of one freeze go to a provider-variance table, never into n. DECISIONS.md: "P0-1: one record per prediction".
- The Modal start-time fields in `modal app list --json` are `app_id`, `description` and `created_at` (not the table headers "App ID" and "Created at"). The runner names the app `chipcast-<first 16 hex of the manifest sha256>`, and `settle` refuses the order check without that name. DECISIONS.md: "Modal provider-time field"; "P1-1 (b) closed as the review specified".
- `card update` stores measured numbers next to the spec numbers, in a `measured` sub-key. v2 said measured numbers replace the spec numbers. DECISIONS.md: "S13 run record".
- `UPSTREAMS.md` is event-style: a later row with the same name replaces the earlier row, and the gate reads the last row per name. A pin can change after the tag without breaking append-only. DECISIONS.md: "Attribution gate narrowed; S12 review fixes".
- `Manifest` carries `abstentions` and, for calibrated predictions, `calibrated_from`. Both are inside the stamped bytes. DECISIONS.md: "Abstentions in the manifest"; "N2: a measured workload is never held out".
- `held_out` is computed by `settle`, never trusted from the prediction. A workload measured on that chip before the freeze is `held_out=false`, also for `zero_shot` records. DECISIONS.md: "N2: a measured workload is never held out".
- The build phase pushed straight to `main` with no pull requests. The plan text for S10 to S14 says pull request. The issue, pull request, approval flow starts after the tag `v0.1.0`. DECISIONS.md: "Build-phase exception: push to main".
