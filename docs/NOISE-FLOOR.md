# Run-to-run noise floor, step 1 (issue #62)

Source: `scripts/noise_floor.py` reads two measurement files with `git show origin/ledger:...` and writes nothing. Gap per workload: `|a-b| / mean(a,b)`. Reproduce: `uv run --frozen python scripts/noise_floor.py` (`--json` for the numbers).
Suite v0 has 56 workloads in **G = 21 families** (12 gemm, 2 attention, 5 GEMV, copy, launch). The 56 rows are not independent samples.

## H100 SXM, `h100-20261120a` vs `h100-20261120b` (same freeze)

| n | families | median gap | P90 | max | median signed (a-b) | over 10% |
|---|---|---|---|---|---|---|
| 56 | 21 | **30.5%** | 76.0% | 87.5% | +30.5% | 37 of 56 |

**30.5% is the median gap of this one pair.** It is not a repeatability interval, not a threshold, and not go-bar 8: the settled ledger records `a` as `self` and `b` as `provider`, and go-bar 8 needs two providers. Both runs used Modal.

Counts from the two files (cause untested):
- Run `a` took longer than `b` on all 38 workloads where `b` took under 0.1 ms, and on 14 of the other 18.
- The split uses `b`'s own value, which favors "`a` longer" by construction; a split that ignores which run is which was not made.
- On those 18, the median gap is 1.9% (largest 19.0%). On the 38, the median ratio `a`/`b` is 1.9 (range 1.02 to 2.56).
- `launch.empty`: 0.0077 ms in `a`, 0.0068 ms in `b` (gap 12.7%). One untested hypothesis: a launch or clock-ramp difference.
- For scale only: the H100 predictors score 29% to 34% MdAPE on run `b`. Source: report `v0.1-h100` on the `ledger` branch (`reports/v0.1-h100.md`, T1 Hopper): `wave_scaling` 29.1%, `spec_roofline` 31.6% and 34.3%. Those cells cover 41 to 44 workloads, not all 56. This pair does not say what accuracy gain is measurable.

One pair cannot tell a lasting difference from random scatter; that needs a third run. Until then it gives no rule for judging an accuracy gain. Issue #65 may use the median as a working minimum effect; that is its choice, not a result here.

## RTX 4090, `rtx4090-20261118a` vs `rtx4090-20261120a`

Two freezes of suite v0. Run `rtx4090-20261120a` shared the GPU with an idle 4B model server.

| n | families | median gap | P90 | max | median signed (a-b) | over 10% |
|---|---|---|---|---|---|---|
| 56 | 21 | 0.7% | 54.1% | 98.2% | -0.6% | 12 of 56 |

Of the 12 workloads over 10%, run `rtx4090-20261118a` took longer on 1 and less on 11. In all 12 the faster run took under 0.1 ms. The shared server is one possible cause (untested). This row is a different condition from the H100 row, not a repeat.

## RTX 4090, event vs CUDA-graph timing (issue #41, 5 Dec 2026)

Two runs of all 56 v0 rows, one minute apart in one session (a: events then graph; b: graph then events), bench code 9d490ea033, through the PC GPU queue. Graph timing (`--timing graph`, `cuda_graph/v1`) replays K calls in one CUDA graph and divides by K. Subset and bar were written before the runs: the 23 rows under 0.1 ms in both stored 4090 runs, and the 11 rows over 1 ms. Reproduce: `uv run --frozen python scripts/noise_floor.py --files A B` on two runs of one method (the files stay on the PC; not in the ledger).

| rows | method | n | median gap | P90 | max |
|---|---|---|---|---|---|
| under 0.1 ms | events | 23 | 7.5% | 58.4% | 105.0% |
| under 0.1 ms | graph | 23 | 0.06% | 1.8% | 45.5% |
| over 1 ms | events | 11 | 0.06% | 1.2% | 1.7% |
| over 1 ms | graph | 11 | 0.01% | 0.13% | 0.34% |
| all 56 | events | 56 | 0.6% | 20.5% | 105.0% |
| all 56 | graph | 56 | 0.04% | 0.42% | 45.5% |

- Pre-registered bar: graph P90 under 10% on the 23 rows (met, 1.8%), and every row over 1 ms within 2% of its event value in the same run (missed: `gemm_fp8.8192x8192x8192` 3.5% in run b, 1.9% in run a). Verdict FAIL, so event timing stays the default.
- At that row the graph value was 3.4273 ms in both runs; the event value moved from 3.4936 to 3.5524 ms, with the power-cap throttle bit set. Cause untested.
- The graph outlier is `gemm_fp8.128x1024x4096` (K 53 in a, 80 in b). K comes from an eager probe that itself varies; a fixed K per row is untested.
- Launch floor: `launch.empty` 8.1 us per launch with events, 0.8 us under graph timing; `launch.graph` (suite g1, events) 0.87 us.
- Graph and eager outputs were bitwise equal on 3 shapes x 2 seeds (`bench/graph_check.py`).
- A same-session pair is not a different-day repeat like the stored 4090 pair above.

## RTX 4090, hybrid timing (issue #41, WP8b, 5 Dec 2026)

`--timing hybrid` times every row with CUDA events, then re-times a row with CUDA-graph replay only when its event median in the same run is under `--hybrid-max-ms` (default 0.18 ms). Each row's method is in its line (`timing`) and in a `HYBRID` stderr line with the event median.

Why 0.18 ms, not 0.1 ms: on the WP8 runs, 0.1 ms puts 2 of the 23 short rows on different methods in runs a and b (`gemm_fp8.16x1024x4096` events 0.0328 vs 0.1008 ms; `gemm_fp8.128x1024x4096` 0.0339 vs 0.1089 ms), so they are never compared. In the 4 stored 4090 event runs (ledger `20261118a`, `20261120a`, WP8 a and b) no row has an event median between 0.1584 and 0.2085 ms; 0.18 ms is near the geometric middle. Cost: the 12 rows at 0.10-0.16 ms also get graph timing, and graph lines are not scored by `settle`.

Two queue jobs 31 minutes apart, a new session (job 1: hybrid then events; job 2: events then hybrid), v0 56 rows, bench code 9732e19405 (the v0 timing path is unchanged by the rebase onto #103, which only adds `copy_h2d`). The bar was written before the runs. Reproduce: `uv run --frozen python scripts/noise_floor.py --files A B --per-row`.

| rows | method | n | median gap | P90 | max |
|---|---|---|---|---|---|
| under 0.1 ms (the WP8 23) | hybrid (all graph) | 23 | 0.17% | 1.1% | 42.0% |
| under 0.1 ms (the WP8 23) | events | 23 | 1.2% | 16.7% | 105.9% |
| over 1 ms (the WP8 11) | hybrid (all events) | 11 | 0.05% | 0.8% | 5.4% |
| over 1 ms (the WP8 11) | events | 11 | 0.01% | 1.8% | 2.1% |
| 0.1-1 ms, graph | hybrid | 12 | 0.06% | 0.6% | 0.9% |
| 0.1-1 ms, events | hybrid | 10 | 0.7% | 2.9% | 3.9% |

- Bar: all 23 short rows on graph in both runs (met, 23/23); short-row P90 under 5% (met, 1.1%); all 11 long rows on events in both runs and P90 at most 2% (met, 0.8%); 8 of 8 gates, replay 220 records as on main (met); jobs clean (met). Verdict PASS. Hybrid stays an option; the default stays events, because graph lines are not scored.
- Rows over 1 ms run the same event code as `--timing events`. Their 5.4% maximum (`gemm_bf16.2048x12288x4096`, 1.2118 vs 1.2792 ms) is event noise, not the hybrid.
- The short-row outliers are again `gemm_fp8.128x1024x4096` (K 47 vs 77) and `gemm_fp8.16x1024x4096` (K 57 vs 83). A fixed K per row is untested.
- In this session no row came near 0.1 ms under events, so 0.1 ms would have given the same split here. The case for 0.18 ms rests on the WP8 and ledger runs.

## Step 2: control-subset drift (5 Dec 2026)

A fixed control subset runs at the start and the end of a bench session. Drift = median gap `|end-start| / mean` over the control rows. A session is flagged when its drift is over the noise floor of the same rows. It is a report flag; `settle` does not change. Reproduce: `uv run --frozen python scripts/control_drift.py --calibrate RUN... --session NAME=START,END` (`--json` for the numbers; `--floor F` to use a fixed floor).

Rules written before the numbers were computed (offload-referee G3 pre-registration, 5 Dec 2026):
- Control rows (4090, suite v0): the 11 rows over 1 ms (`V0_RTX4090_CONTROL`). Both `--timing events` and `--timing hybrid` time them with events, so start and end use one method. A row timed by another method in one pass is dropped and listed.
- Noise floor F: the median over all between-session pairs of the pair's median control gap. Calibration runs, one event pass per clean session: `rtx4090-20261118a`, WP8 a, WP8 b, WP8b job 1, WP8b job 2 (5 sessions, 10 pairs). `rtx4090-20261120a` (shared GPU) is reported only.
- Flag when drift > F. Evaluable sessions: WP8b job 1 (hybrid, then events) and job 2 (events, then hybrid). The WP8 jobs have one event pass each.

| | value |
|---|---|
| noise floor F (10 pairs) | **0.056%** (pairs 0.007% to 0.578%) |
| WP8b job 1 drift (n 11) | 0.073%, P90 3.0%, max 5.6%: **flag** |
| WP8b job 2 drift (n 11) | 0.035%, P90 1.2%, max 1.2%: no flag |

- 7 of the 10 pairs are same-day sessions (medians 0.007% to 0.060%). The 3 pairs with `rtx4090-20261118a` are 0.17% to 0.58%. So F is in effect a same-day floor; the job 1 flag is 0.017 points over it.
- Reported only: `rtx4090-20261120a` against the 5 runs, 0.09% to 0.55%. On all 56 rows the floor would be 0.59%; 35 of 56 rows change method between a hybrid and an events pass, so only 21 rows compare.
- Still parked: a tolerance in the `replay` gate (protected; issue #52 says add no gates). The bench does not yet run the control rows by itself at start and end; today a session needs two passes.
