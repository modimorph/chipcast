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

## Deferred (step 2, not built)

Run a fixed control subset at the start and end of each bench session; flag drift above a threshold calibrated on control runs. One pair cannot calibrate it. Also parked: a tolerance in the `replay` gate (protected; issue #52 says add no gates).
