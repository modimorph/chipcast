# Offload kinds, wrapped predictors and graph timing (versions 0.27.0 to 0.42.0)

This page explains what versions 0.27.0 to 0.42.0 added for issues #83, #16, #41 and #62, and what the 4090 runs showed. Every number names its source: a ledger report (`git show origin/ledger:reports/<name>.md`), an issue comment, or a result file of the offload referee run (a separate private tool; its files are not in this repository).

## 1. New workload kinds

| Kind | Params | Families | Bandwidth term | Predictors that answer | Measured on the 4090 |
|---|---|---|---|---|---|
| `copy_h2d` | `bytes`, `pinned` 0 or 1 | `copy_h2d.pinned`, `copy_h2d.pageable` | card field `pcie_gb_s` (per direction; rtx4090 31.5 GB/s, the PCIe 4.0 x16 spec) | `spec_roofline`, `wave_scaling`, `host_link`; `roofline_floor` and `eff_transfer` abstain | yes, suite `h2d1` (22 rows, 1 MiB to 1 GiB) |
| `attn_prefill` | `batch` (B), `heads_q`, `heads_kv` (H), `seq_q`, `seq_kv` (S), `head_dim` (D), `causal` | per shape | card `bw`, bf16 tensor peak | `spec_roofline` | no: there is no bench for this kind yet |
| `nvme_read` | `bytes`, `direct` 0 or 1 | `nvme_read.direct`, `nvme_read.buffered` | host number `nvme` | none yet: `spec_roofline` and `roofline_floor` abstain until a host profile holds it | no |
| `moe_offload_decode` | `expert_bytes`, `dense_bytes`, `resident_share`, `cpu_share`, `moe_cache_mib`, `metric` (`tok_s` or `pp_tok_s`) | per model and tier | split by `workloads.offload_bytes` into VRAM, host RAM read by CPU experts, and PCIe uploads | only the wrapped `oref_*` predictors; every single-call predictor abstains | yes, suites `oref_blind` and `oref_h1` |

- `copy_h2d`, `nvme_read` and `moe_offload_decode` are freeze-first (`freeze_order.FREEZE_FIRST_KINDS`): a measurement of such a row is refused unless an earlier freeze covers it. Every `oref_*` suite row is freeze-first too.
- Pinned checks (tests): `spec_roofline` on `copy_h2d` 12.3e9 bytes on rtx4090 = 390.5 ms (the same bytes as `copy` = 24.40 ms); `attn_prefill` B 1, H 56, S 74,300, D 128, non-causal, bf16 on rtx4090 = 958.13 ms.
- `attn_prefill` refuses `heads_q` not divisible by `heads_kv`, a causal row with `seq_q` above `seq_kv`, and any dimension above 2^31.
- `bench/run_suite.py` records the PCIe link (`loaded_pcie_link_gen`, `loaded_pcie_link_width` and their maxima) while copies run. A link below its maximum prints a `PCIE` note.

```bash
uv run --frozen python bench/run_suite.py --dry-run --suite suites/h2d1.yaml | wc -l   # 22 rows, no GPU
uv run --frozen chipcast predict --chip rtx4090 --suite h2d1 --predictors spec_roofline,host_link   # 44 predictions
```

## 2. Wrapped predictors

A wrapped predictor does not model the chip. It reads another tool's frozen output and checks each file's sha256 against the workload params, so chipcast can score that tool like any other predictor.

| Predictor | Tier | Reads | Abstains when |
|---|---|---|---|
| `llmfit_estimate` | baseline | frozen llmfit 1.1.20 JSON per row (`research/llmfit/h2/`), suite `oref_h2` (35 rows x `tok_s`, `pp_tok_s`) | label `measured_*` or `calibrated`; every `pp_tok_s` row (llmfit makes no prompt-speed claim) |
| `oref_offload` | candidate | the offload referee's stamped `oref.manifest/v1`, arm `offload_budget@0.1.0:roofline` | label other than `estimated` |
| `oref_llmfit` | baseline | the same manifest, arm `llmfit@1.1.20:as_shipped` | label other than `estimated` (every `pp512` row: `unsupported`) |

- Suites: `oref_ob1` (referee offload_budget v1), `oref_blind` (blind grid `oref.w3.blind_grid.v1`, 66 workloads) and `oref_h1` (H1 grid `oref.wp10.h1.v1`, 88 workloads). Data in `research/oref/`.
- `python -m chipcast.oref_suite rebind` moves referee measurement lines onto a chipcast freeze. It needs `--run-id`, checks the referee freeze and sha, and refuses two lines for one workload.
- llmfit pin: 1.1.20 (3 Nov 2026), the newest release at least 14 days old (DECISIONS.md). 1.1.22 is scored as a second arm only.

```bash
uv run --frozen chipcast predict --chip rtx4090 --suite oref_h1 --predictors oref_offload,oref_llmfit   # 132 predictions, 44 abstentions
uv run --frozen chipcast predict --chip rtx4090 --suite oref_h2 --predictors llmfit_estimate             # 35 predictions, 35 abstentions
```

## 3. host_link (descriptive only)

- `host_link` (candidate) predicts `copy_h2d` as bytes divided by the measured host-to-device rate in a host profile (`hosts/pc4090.yaml`: gen 4 x8 link, H2D pinned 12.56 GB/s, pageable 11.70 GB/s). Other kinds, and chips without a profile, abstain. The card keeps the x16 chip spec; `spec_roofline` is unchanged.
- It is calibrated in substance: the profile was measured on the same host and the same byte sizes before the first `h2d1` freeze. The records say `zero_shot` only because the freeze path has no other mode for such inputs. Do not pool it with zero-shot predictors.
- Run `cc83e-wp6e-run1` (freeze `h2d1.rtx4090.20261205T143307`, 44 records ok): `host_link` MdAPE 2.2% (pinned 0.6%, pageable 8.9%, max 20.1%), 21 of 22 in its 80% band; `spec_roofline` 62.0%, 0 of 22 (offload referee file `wp6e-report.md`; issue #83 comment of 5 Dec 14:52Z).
- The scored cell is INSUFFICIENT: kind `copy_h2d` has 2 families and 22 rows, below min_n 30 and min_families 5. Since 0.40.0, `freeze --bar` refuses such a bar before it reaches the ledger (`prereg.bar_file` raises `BarError`).

## 4. CUDA-graph and hybrid timing (opt-in)

| Option | What it does | Default |
|---|---|---|
| `bench/run_suite.py --timing events` | CUDA events around each call | yes |
| `--timing graph` | K calls in one CUDA graph (K makes a replay about 1 ms, at least the pool length, at most 4096); replay timed by events, divided by K. Lines carry `timing: cuda_graph/v1` and `graph_calls` | no |
| `--timing hybrid` | events for every row; a row whose event median is under `--hybrid-max-ms` (default 0.18 ms) is re-timed with graph replay | no |

- Graph-timed lines never settle against event-timed predictions (`Measurement` refuses them). `scripts/noise_floor.py --files A B` refuses a mixed pair; `--per-row` pairs rows by their own method.
- Measured bars on the 4090 (bars written before the runs; details in `docs/NOISE-FLOOR.md`):

| Run pair | 23 rows under 0.1 ms, P90 run-to-run gap | Rows over 1 ms | Bar |
|---|---|---|---|
| WP8, events vs graph, 1 min apart | events 58.4%, graph 1.8% | graph within 3.5% of events (limit 2%, missed on one fp8 GEMM) | FAIL: events stay the default |
| WP8b, hybrid, 31 min apart | events 16.7%, hybrid 1.1% | stay on events, P90 0.8% | met |

- Control-subset drift (issue #62 step 2, 0.42.0): floor 0.056% over 10 between-session pairs; WP8b job 1 drift 0.073% (flag), job 2 0.035%. `scripts/control_drift.py`; write-up in `docs/NOISE-FLOOR.md`.

## 5. Results on the RTX 4090 (5 Dec 2026), honest

| Freeze | Cell | n, families | MdAPE [95% CI] | Bar | Source |
|---|---|---|---|---|---|
| `oref_blind.rtx4090.20261205T142138` | `oref_offload`, kind `moe_offload_decode`, zero_shot | 30, 5 | 22.49% [10.35%, 47.35%] | at most 20%: **FAIL** | ledger `reports/w3bg-oref-blind-rtx4090-cache.md`; referee file `w3-cc-offload.json`; issue #83 comment of 5 Dec 15:51Z |
| same | `oref_offload`, kind `all` | 52, 13 | 11.8% [8.3%, 36.1%] | none | same report |
| same | `oref_llmfit` | 27 | INSUFFICIENT | none | same report |
| `oref_h1` (H1 grid) | `oref_offload`, kind `all` | 84, 12 | 13.88% (tg128 12.36%, n 43) | at most 20%, min_n 30, min_families 5: **MET** | referee file `h1-score.json` |
| same | `oref_llmfit`, tg128 | 43, 12 | 73.97% | reference arm | `h1-score.json` |

- The blind FAIL comes from the 10 expert-cache rows: they have MdAPE 59.9%, and all 6 tg128 cache rows are under-predicted by 48-78%. Without them the cell is 14.25% (n 20, 3 families), which is descriptive and INSUFFICIENT, not a verdict.
- The H1 claim covers the static offload tier only; the cache subgroup stays above 30%.
- chipcast has no verdict command yet (`prereg.py`): both verdicts were computed with `score.bar_status` on the records of one freeze.
- The ledger report `reports/h1-oref-rtx4090.md` pools every `oref_*` record on the ledger (136 rows, 13.7%). Use the per-freeze numbers above for the bar.
- llmfit as an external tool (go-bar item 9, issue #16): tg128 MdAPE 46.21% on 14 offload rows of the H2 grid, 20.63% on 12 dense rows; it holds only when all experts are on the CPU (3.5-6.2%, 3 rows).
