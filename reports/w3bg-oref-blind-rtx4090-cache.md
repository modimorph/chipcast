# oref blind grid, RTX 4090, expert-cache rows (run w3bg-cc2)

Bootstrap: 2000 resamples, seed 20261117. Rank accuracy uses absolute predictions only. Pairs with a measured gap under 10% are close calls and are excluded from the ranking bar.

Residual risk of the order proof: the provider time shows that a Modal app with the frozen name started after the freeze, but Modal signs nothing, so a dishonest author could start an empty app with that name and run the real job elsewhere first.

go-bar item 1: FAIL (110 target records)

Target records are settled records on a rented chip. For these the provider did not prove that the run started more than 60 s after the freeze (order_witness=self, or the order check failed). They are excluded from scoring and counted above.

## T0 own machine (calibration source only, never a headline)

n_chips = 1. These intervals are over workloads on one chip. They are not intervals over chips.

| predictor | mode | class | kind | instr_match | slice | n | families | MdAPE [95% CI] | P90 | signed bias | coverage [95% Wilson] | rank accuracy [95% Wilson] | close calls | k |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| spec_roofline | zero_shot | transferable | all | same | out | 44 | 13 | 11.5% [9.0%, 16.3%] | 63.6% | -11.5% | 75% [61%, 85%] | 98% [97%, 99%] (772 pairs; Wilson over pairs, optimistic) | 51 |  |
| spec_roofline | zero_shot | transferable | copy | same | out | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | gemm | same | out | 41 | 12 | 13.5% [10.6%, 16.5%] | 64.5% | -13.5% | 73% [58%, 84%] | 98% [97%, 99%] (769 pairs; Wilson over pairs, optimistic) | 51 |  |
| host_link | zero_shot | transferable | all | unknown | out | 22 | 2 | INSUFFICIENT (n=22, families=2), do not trust | | | | | | |
| oref_llmfit | zero_shot | transferable | all | unknown | out | 27 | 13 | INSUFFICIENT (n=27, families=13), do not trust | | | | | | |
| oref_offload | zero_shot | transferable | all | unknown | out | 52 | 13 | 11.8% [8.3%, 36.1%] | 71.3% | +4.5% | 65% [52%, 77%] | 96% [94%, 97%] (641 pairs; Wilson over pairs, optimistic) | 25 |  |
| spec_roofline | zero_shot | transferable | all | unknown | out | 33 | 9 | 60.6% [11.0%, 62.4%] | 62.9% | -60.6% | 21% [11%, 38%] | 100% [98%, 100%] (243 pairs; Wilson over pairs, optimistic) | 13 |  |
| spec_roofline | zero_shot | transferable | attn_decode | unknown | out | 6 | 2 | INSUFFICIENT (n=6, families=2), do not trust | | | | | | |
| host_link | zero_shot | transferable | copy_h2d | unknown | out | 22 | 2 | INSUFFICIENT (n=22, families=2), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | copy_h2d | unknown | out | 22 | 2 | INSUFFICIENT (n=22, families=2), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | gemv | unknown | out | 5 | 5 | INSUFFICIENT (n=5, families=5), do not trust | | | | | | |
| oref_llmfit | zero_shot | transferable | llm_decode | unknown | out | 11 | 8 | INSUFFICIENT (n=11, families=8), do not trust | | | | | | |
| oref_offload | zero_shot | transferable | llm_decode | unknown | out | 22 | 8 | INSUFFICIENT (n=22, families=8), do not trust | | | | | | |
| oref_llmfit | zero_shot | transferable | moe_offload_decode | unknown | out | 16 | 5 | INSUFFICIENT (n=16, families=5), do not trust | | | | | | |
| oref_offload | zero_shot | transferable | moe_offload_decode | unknown | out | 30 | 5 | 22.5% [10.4%, 47.4%] | 71.6% | +4.7% | 53% [36%, 70%] | 94% [92%, 96%] (412 pairs; Wilson over pairs, optimistic) | 23 |  |

- close calls (measured gap under 10%): 89 pairs, excluded from the ranking bar.

## T1 Hopper

n_chips = 1. These intervals are over workloads on one chip. They are not intervals over chips.

| predictor | mode | class | kind | instr_match | slice | n | families | MdAPE [95% CI] | P90 | signed bias | coverage [95% Wilson] | rank accuracy [95% Wilson] | close calls | k |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| wave_scaling | zero_shot | transferable | all | differs | out | 41 | 12 | 29.1% [16.5%, 44.6%] | 61.9% | -29.1% | 34% [22%, 49%] | 97% [96%, 98%] (754 pairs; Wilson over pairs, optimistic) | 66 |  |
| wave_scaling | zero_shot | transferable | gemm | differs | out | 41 | 12 | 29.1% [16.5%, 44.6%] | 61.9% | -29.1% | 34% [22%, 49%] | 97% [96%, 98%] (754 pairs; Wilson over pairs, optimistic) | 66 |  |
| spec_roofline | zero_shot | transferable | all | same | out | 44 | 13 | 31.6% [22.6%, 51.9%] | 87.0% | -31.6% | 23% [13%, 37%] | 96% [94%, 97%] (757 pairs; Wilson over pairs, optimistic) | 66 |  |
| wave_scaling | zero_shot | transferable | all | same | out | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | copy | same | out | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | | | | | | |
| wave_scaling | zero_shot | transferable | copy | same | out | 3 | 1 | INSUFFICIENT (n=3, families=1), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | gemm | same | out | 41 | 12 | 34.3% [25.7%, 55.2%] | 87.6% | -34.3% | 17% [9%, 31%] | 95% [94%, 97%] (754 pairs; Wilson over pairs, optimistic) | 66 |  |
| spec_roofline | zero_shot | transferable | all | unknown | out | 11 | 7 | INSUFFICIENT (n=11, families=7), do not trust | | | | | | |
| wave_scaling | zero_shot | transferable | all | unknown | out | 11 | 7 | INSUFFICIENT (n=11, families=7), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | attn_decode | unknown | out | 6 | 2 | INSUFFICIENT (n=6, families=2), do not trust | | | | | | |
| wave_scaling | zero_shot | transferable | attn_decode | unknown | out | 6 | 2 | INSUFFICIENT (n=6, families=2), do not trust | | | | | | |
| spec_roofline | zero_shot | transferable | gemv | unknown | out | 5 | 5 | INSUFFICIENT (n=5, families=5), do not trust | | | | | | |
| wave_scaling | zero_shot | transferable | gemv | unknown | out | 5 | 5 | INSUFFICIENT (n=5, families=5), do not trust | | | | | | |

- close calls (measured gap under 10%): 132 pairs, excluded from the ranking bar.

Bars (point, 95% interval, n):
- wave_scaling zero_shot instr_match=differs slice=out: MdAPE 29.1% [16.5%, 44.6%], n=41: bar <= 20%: fail
  - coverage 34% [22%, 49%], n=41: bar 70-90%: fail
  - rank accuracy 97% [96%, 98%], 754 pairs: bar >= 80%: pass (Wilson over pairs, optimistic)
- spec_roofline zero_shot instr_match=same slice=out: MdAPE 31.6% [22.6%, 51.9%], n=44: bar <= 20%: fail
  - coverage 23% [13%, 37%], n=44: bar 70-90%: fail
  - rank accuracy 96% [94%, 97%], 757 pairs: bar >= 80%: pass (Wilson over pairs, optimistic)
- wave_scaling zero_shot instr_match=same slice=out: INSUFFICIENT (n=3, families=1), do not trust
- spec_roofline zero_shot instr_match=unknown slice=out: INSUFFICIENT (n=11, families=7), do not trust
- wave_scaling zero_shot instr_match=unknown slice=out: INSUFFICIENT (n=11, families=7), do not trust

## Rough prior: eff_transfer

Outside the slice, the expected error is about 2-3x. That is the default, not an edge case. In v0.1 most GEMM and attention workloads on H100 and B200 will be out of slice, because the targets issue `wgmma`/`tcgen05`. The predictor will mostly abstain, and that is correct.

Abstentions: 56 (large_enough: 16, many_waves: 51, roof_side_margin: 15, same_instruction_class: 52).
In-slice records only. This table never enters a tier headline.

No in-slice eff_transfer records.

## Spend: spent vs needed

2026-12: $0.00 counted (billed $0.00, open run estimates $0.00). Unspent money is not a target. The month ceiling is $500.00, room left $500.00.

v0.1 cap: rented total $0.06 of $5.00, room left $4.94.

No rented run is counted in this month.

## Repeat runs, not held out (not in n)

Records whose chip+workload was measured before their freeze (N2: not held out) and whose (predictor, mode, workload, chip) is already scored from another freeze. They are repeat measurements, not new predictions: never in n, never in a cell, no interval. The median error below is descriptive only (lead decision 20 Nov 2026).

| chip | tier | run | predictor | mode | records | median abs error (descriptive) |
|---|---|---|---|---|---|---|
| rtx4090 | T0 | cc83e-wp6e-run1 | spec_roofline | zero_shot | 22 | 62.0% |
| rtx4090 | T0 | rtx4090-20261120a | spec_roofline | zero_shot | 55 | 13.7% |

## Excluded records

- 77 x repeat run, not held out: the same (predictor, mode, workload, chip) is already scored from another freeze
- 110 x settlement not valid

## Pre-registered bars

Bar files found in each freeze's slot. When a file was committed is not checked here.
Verdict and verification arrive in a later release.

- h2d1.rtx4090.20261205T130952: bar file ledger/bars/8e44b95560b396589179ac4b69de0e7eada05f695d9a744bf81e197c4337f949.rtx4090.json (not verified)
- h2d1.rtx4090.20261205T143307: bar file ledger/bars/e82a237d0399b3edbdba3ac486d0f9f0f267ca629c0ed341cc14e436fd67d5c4.rtx4090.json (not verified)
- llm1.rtx4090.20261204T213757: no bar file
- oref_blind.rtx4090.20261205T142138: bar file ledger/bars/0708a424104ca2e9ae75cd5b792a536c358fa21a17abf86bb035914bf502dca0.rtx4090.json (not verified)
- pb1.rtx4090.20261204T233253: no bar file
- pb1llm.rtx4090.20261204T235255: no bar file
- pb1qwen.rtx4090.20261204T235246: no bar file
- pb2llm.rtx4090.20261205T010440: no bar file
- pb2qwen.rtx4090.20261205T010425: no bar file
- v0.h100_sxm.20261120T125411: no bar file
- v0.rtx4090.20261117T214513: no bar file
- v0.rtx4090.20261120T150226: no bar file

## Kernel sanity (flagged for review)

Derived from the kernel names stored with the measurement lines. It changes no score and no score depends on it. A kernel name does not show which instructions ran.
A line is flagged for review when a kernel name holds an `sm<NN>` tag that differs from the card's arch. A line with tags for two architectures is flagged.
Lines with no `sm<NN>` tag were NOT checked, whatever else their names say (for example `cutlass_80_*` or `ampere_*`). No such line can be flagged by this check.

Lines read: 320. Counted: 320. No readable card for the chip: 0. Unreadable lines: 0. Held out (or shape unreadable), not scanned: 0.

| chip | flagged for review | sm tag agrees with card | untagged (not checked) | no kernel name |
|---|---|---|---|---|
| h100_sxm | 12 | 90 | 2 | 8 |
| rtx4090 | 0 | 36 | 70 | 102 |

Flagged for review: 12. 0 kept out of claims: no step removes a flagged line from a score yet.

- h100_sxm h100-20261120a attn_decode.b1.kv1024
- h100_sxm h100-20261120a attn_decode.b1.kv32768
- h100_sxm h100-20261120a attn_decode.b1.kv8192
- h100_sxm h100-20261120a attn_decode.b8.kv1024
- h100_sxm h100-20261120a attn_decode.b8.kv32768
- h100_sxm h100-20261120a attn_decode.b8.kv8192
- h100_sxm h100-20261120b attn_decode.b1.kv1024
- h100_sxm h100-20261120b attn_decode.b1.kv32768
- h100_sxm h100-20261120b attn_decode.b1.kv8192
- h100_sxm h100-20261120b attn_decode.b8.kv1024
- h100_sxm h100-20261120b attn_decode.b8.kv32768
- h100_sxm h100-20261120b attn_decode.b8.kv8192

## Per-family medians (descriptive)

These tables describe the settled rows of each scored cell, family by family. They show which families carry a cell's number. They are no test, no interval, no ranking and no threshold. Each table is one predictor's cell; every number is a median over the settled rows of that cell only, and rows of other cells are not in it. A row is one workload on one chip. Settled rows here are the rows the scorer counts: invalid settlements, duplicates and repeat runs are out, as in n. Rough-prior (eff_transfer) cells are not shown here. Until the records carry their suite (PR #56), a row's suite is read from its workload id, so suites sharing ids look alike. Where exactly two predictors' cells share a heading, a side-by-side table follows; its scope lines say how many of each predictor's rows sit in other cells.

### T0 transferable, slice out, kind all, zero_shot: spec_roofline (instr_match same)

Suite: v0. G = 13, the families with rows in this table. Suite v0 has 21 families: 13 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| copy | 3 | 9.0% |
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 65.9% |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 12.6% |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 6.9% |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 14.3% |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 21.4% |
| gemm_bf16.square | 4 | 4.7% |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 86.8% |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 15.0% |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 11.1% |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 16.6% |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 54.7% |
| gemm_fp8.square | 3 | 2.0% |

- spec_roofline (instr_match same): median 11.5% over 44 rows; most rows in one family: gemm_bf16.qwen3_8b.1024x4096, 4 of 44 (9%).

### T0 transferable, slice out, kind all, zero_shot: oref_offload (instr_match unknown)

Suite: v0. G = 13, the families with rows in this table. Suite v0 has 21 families: 13 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| llm_decode.gemma-3-4b.static_offload | 6 | 8.5% |
| llm_decode.gpt-oss-20b.dense | 2 | 41.6% |
| llm_decode.lfm2-8b-a1b.dense | 2 | 30.3% |
| llm_decode.llama-3.1-8b.dense | 2 | 3.2% |
| llm_decode.llama-3.1-8b.static_offload | 4 | 8.2% |
| llm_decode.qwen3.5-4b-f16.static_offload | 2 | 6.5% |
| llm_decode.qwen3.8-27b.static_offload | 2 | 5.1% |
| llm_decode.qwen4-35b-a3b.dense | 2 | 102.9% |
| moe_offload_decode.gpt-oss-20b.moe_cache | 5 | 48.5% |
| moe_offload_decode.gpt-oss-20b.static_offload | 6 | 4.9% |
| moe_offload_decode.lfm2-8b-a1b.static_offload | 6 | 27.8% |
| moe_offload_decode.qwen4-35b-a3b.moe_cache | 5 | 71.4% |
| moe_offload_decode.qwen4-35b-a3b.static_offload | 8 | 13.0% |

- oref_offload (instr_match unknown): median 11.8% over 52 rows; most rows in one family: moe_offload_decode.qwen4-35b-a3b.static_offload, 8 of 52 (15%).

### T0 transferable, slice out, kind all, zero_shot: spec_roofline (instr_match unknown)

Suite: v0. G = 9, the families with rows in this table. Suite v0 has 21 families: 9 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| attn_decode.b1 | 3 | 32.9% |
| attn_decode.b8 | 3 | 9.5% |
| copy_h2d.pageable | 11 | 62.5% |
| copy_h2d.pinned | 11 | 60.2% |
| decode_gemv.1024x4096 | 1 (one row) | 69.8% |
| decode_gemv.12288x4096 | 1 (one row) | 9.0% |
| decode_gemv.151936x4096 | 1 (one row) | 5.3% |
| decode_gemv.4096x12288 | 1 (one row) | 11.0% |
| decode_gemv.4096x4096 | 1 (one row) | 18.4% |

- spec_roofline (instr_match unknown): median 60.6% over 33 rows; most rows in one family: copy_h2d.pageable, 11 of 33 (33%).

### T0 transferable, slice out, kind gemm, zero_shot: spec_roofline (instr_match same)

Suite: v0. G = 12, the families with rows in this table. Suite v0 has 21 families: 12 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 65.9% |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 12.6% |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 6.9% |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 14.3% |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 21.4% |
| gemm_bf16.square | 4 | 4.7% |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 86.8% |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 15.0% |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 11.1% |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 16.6% |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 54.7% |
| gemm_fp8.square | 3 | 2.0% |

- spec_roofline (instr_match same): median 13.5% over 41 rows; most rows in one family: gemm_bf16.qwen3_8b.1024x4096, 4 of 41 (10%).

### T0 transferable, slice out, kind moe_offload_decode, zero_shot: oref_offload (instr_match unknown)

Suite: v0. G = 5, the families with rows in this table. Suite v0 has 21 families: 5 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| moe_offload_decode.gpt-oss-20b.moe_cache | 5 | 48.5% |
| moe_offload_decode.gpt-oss-20b.static_offload | 6 | 4.9% |
| moe_offload_decode.lfm2-8b-a1b.static_offload | 6 | 27.8% |
| moe_offload_decode.qwen4-35b-a3b.moe_cache | 5 | 71.4% |
| moe_offload_decode.qwen4-35b-a3b.static_offload | 8 | 13.0% |

- oref_offload (instr_match unknown): median 22.5% over 30 rows; most rows in one family: moe_offload_decode.qwen4-35b-a3b.static_offload, 8 of 30 (27%).

### T1 transferable, slice out, kind all, zero_shot: wave_scaling (instr_match differs)

Suite: v0. G = 12, the families with rows in this table. Suite v0 has 21 families: 12 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 61.6% |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 13.2% |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 11.8% |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 16.9% |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 38.2% |
| gemm_bf16.square | 4 | 23.4% |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 60.2% |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 41.0% |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 5.9% |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 44.5% |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 55.9% |
| gemm_fp8.square | 3 | 29.9% |

- wave_scaling (instr_match differs): median 29.1% over 41 rows; most rows in one family: gemm_bf16.qwen3_8b.1024x4096, 4 of 41 (10%).

### T1 transferable, slice out, kind all, zero_shot: spec_roofline (instr_match same)

Suite: v0. G = 13, the families with rows in this table. Suite v0 has 21 families: 13 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| copy | 3 | 11.7% |
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 86.6% |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 22.6% |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 10.7% |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 26.5% |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 55.2% |
| gemm_bf16.square | 4 | 32.2% |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 94.2% |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 47.5% |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 14.6% |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 47.8% |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 80.9% |
| gemm_fp8.square | 3 | 34.3% |

- spec_roofline (instr_match same): median 31.6% over 44 rows; most rows in one family: gemm_bf16.qwen3_8b.1024x4096, 4 of 44 (9%).

#### Side by side: wave_scaling (instr_match differs) and spec_roofline (instr_match same)

| family | rows | median abs error, wave_scaling (instr_match differs) | median abs error, spec_roofline (instr_match same) | difference (pp) |
|---|---|---|---|---|
| copy | 0/3 | no rows in this cell | 11.7% | n/a (a predictor has no rows) |
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 61.6% | 86.6% | -24.9 |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 13.2% | 22.6% | -9.4 |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 11.8% | 10.7% | +1.1 |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 16.9% | 26.5% | -9.6 |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 38.2% | 55.2% | -17.0 |
| gemm_bf16.square | 4 | 23.4% | 32.2% | -8.8 |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 60.2% | 94.2% | -33.9 |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 41.0% | 47.5% | -6.5 |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 5.9% | 14.6% | -8.7 |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 44.5% | 47.8% | -3.2 |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 55.9% | 80.9% | -25.0 |
| gemm_fp8.square | 3 | 29.9% | 34.3% | -4.4 |

- G for this table: wave_scaling (instr_match differs) has rows in 12 of 21 families of suite v0; spec_roofline (instr_match same) has rows in 13 of 21 families of suite v0. The table lists 13 families (those of either).

- wave_scaling (instr_match differs): Scope: 41 of 55 settled rows of this predictor (same tier, class, slice, kind and mode) are in this cell; the other 14 are in cells with another instr_match value or too few rows. Those cells: instr_match same (3 rows, no table here); instr_match unknown (11 rows, no table here).
- spec_roofline (instr_match same): Scope: 44 of 55 settled rows of this predictor (same tier, class, slice, kind and mode) are in this cell; the other 11 are in cells with another instr_match value or too few rows. Those cells: instr_match unknown (11 rows, no table here).

Difference = wave_scaling (instr_match differs) minus spec_roofline (instr_match same), in percentage points. It is computed from unrounded medians and can differ by 0.1 from the printed values. It is shown only when the two predictors have the same rows in the family (same chips, workloads and runs, same number of rows per workload).

### T1 transferable, slice out, kind gemm, zero_shot: wave_scaling (instr_match differs)

Suite: v0. G = 12, the families with rows in this table. Suite v0 has 21 families: 12 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 61.6% |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 13.2% |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 11.8% |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 16.9% |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 38.2% |
| gemm_bf16.square | 4 | 23.4% |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 60.2% |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 41.0% |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 5.9% |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 44.5% |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 55.9% |
| gemm_fp8.square | 3 | 29.9% |

- wave_scaling (instr_match differs): median 29.1% over 41 rows; most rows in one family: gemm_bf16.qwen3_8b.1024x4096, 4 of 41 (10%).

### T1 transferable, slice out, kind gemm, zero_shot: spec_roofline (instr_match same)

Suite: v0. G = 12, the families with rows in this table. Suite v0 has 21 families: 12 of 21 are here.

| family | rows | median abs error |
|---|---|---|
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 86.6% |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 22.6% |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 10.7% |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 26.5% |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 55.2% |
| gemm_bf16.square | 4 | 32.2% |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 94.2% |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 47.5% |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 14.6% |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 47.8% |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 80.9% |
| gemm_fp8.square | 3 | 34.3% |

- spec_roofline (instr_match same): median 34.3% over 41 rows; most rows in one family: gemm_bf16.qwen3_8b.1024x4096, 4 of 41 (10%).

#### Side by side: wave_scaling (instr_match differs) and spec_roofline (instr_match same)

| family | rows | median abs error, wave_scaling (instr_match differs) | median abs error, spec_roofline (instr_match same) | difference (pp) |
|---|---|---|---|---|
| gemm_bf16.qwen3_8b.1024x4096 | 4 | 61.6% | 86.6% | -24.9 |
| gemm_bf16.qwen3_8b.12288x4096 | 4 | 13.2% | 22.6% | -9.4 |
| gemm_bf16.qwen3_8b.151936x4096 | 3 | 11.8% | 10.7% | +1.1 |
| gemm_bf16.qwen3_8b.4096x12288 | 4 | 16.9% | 26.5% | -9.6 |
| gemm_bf16.qwen3_8b.4096x4096 | 4 | 38.2% | 55.2% | -17.0 |
| gemm_bf16.square | 4 | 23.4% | 32.2% | -8.8 |
| gemm_fp8.qwen3_8b.1024x4096 | 3 | 60.2% | 94.2% | -33.9 |
| gemm_fp8.qwen3_8b.12288x4096 | 3 | 41.0% | 47.5% | -6.5 |
| gemm_fp8.qwen3_8b.151936x4096 | 3 | 5.9% | 14.6% | -8.7 |
| gemm_fp8.qwen3_8b.4096x12288 | 3 | 44.5% | 47.8% | -3.2 |
| gemm_fp8.qwen3_8b.4096x4096 | 3 | 55.9% | 80.9% | -25.0 |
| gemm_fp8.square | 3 | 29.9% | 34.3% | -4.4 |

- G for this table: wave_scaling (instr_match differs) has rows in 12 of 21 families of suite v0; spec_roofline (instr_match same) has rows in 12 of 21 families of suite v0. The table lists 12 families (those of either).

- wave_scaling (instr_match differs): Scope: 41 of 41 settled rows of this predictor (same tier, class, slice, kind and mode) are in this cell; the other 0 are in cells with another instr_match value or too few rows. It has no other cells.
- spec_roofline (instr_match same): Scope: 41 of 41 settled rows of this predictor (same tier, class, slice, kind and mode) are in this cell; the other 0 are in cells with another instr_match value or too few rows. It has no other cells.

Difference = wave_scaling (instr_match differs) minus spec_roofline (instr_match same), in percentage points. It is computed from unrounded medians and can differ by 0.1 from the printed values. It is shown only when the two predictors have the same rows in the family (same chips, workloads and runs, same number of rows per workload).


## Provenance

- `chipcast_commit`: `0e98441880e2d742c31dc2309d04b1f9c91f2b60`
- `scorer_sha256`: `664462ef4116d8527ea8d22d323edc12689cf2a5650b808cae1a0963e1548feb`
- `ledger_inputs_sha256`: `e02bc9eeac25e595b9a41ba0ba8d7680cc1cf3cd7a130d56d0910f064f7f1e1b`
