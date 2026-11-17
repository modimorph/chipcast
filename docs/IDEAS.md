# Ideas and projects

What can be built on chipcast next. Each idea says what it needs, what evidence supports or contradicts it, a rough effort, and what it costs under the 4090-first rule. Each idea carries one label: **from the plan** (the v2 and v3 plan documents name it) or **new suggestion** (found while documenting the repository at `6be86a6`).

**Cost rule (4090 first).** Do everything the RTX 4090 or the CPU can do on those. Rent a chip only when the question needs that chip, and write the question down; `spend.py` refuses a rented launch without one. Unspent money is not a target. The v0.1 cap is $5 on Modal. The plan's monthly ceilings are lines, not budgets to spend: H100 $60, H200 $75, B200 $125, B300 $90, one profiler session $25, storage $25, reserve $100.

**Evidence rule.** The numbers below come from papers and posts. They are self-reported unless the text says a third party measured them. None of them is a chipcast result. The only result chipcast has is the T0 table in [PLAN-STATUS.md](PLAN-STATUS.md).

## Summary

| # | Idea | Label | Verdict | Effort | Cost |
|---|---|---|---|---|---|
| 1 | Freeze target-chip predictions before any rental | new suggestion | build now | 0.5 to 1 day | $0 |
| 2 | First rented session (H100 on Modal) | from the plan (S15) | build next | 1 to 2 days | up to $5 |
| 3 | Calibrated path on rented chips | from the plan | build after 2 | 2 to 4 days | inside the H100 and H200 lines |
| 4 | Second provider for H100 and H200 | from the plan | later | 1 to 2 days | inside the H100 and H200 lines |
| 5 | Feature-gap probes on B200 (FP4) | from the plan | later, may be `skipped` | 2 to 3 days | inside the B200 line |
| 6 | Re-check published simulators on our hardware | from the plan | build, it is a go-bar item | 2 to 4 days | $0 on the 4090 |
| 7 | Learned efficiency term | from the plan | wait for 200 records per tier | 3 to 5 days | $0 |
| 8 | Spec-release prospective set (tier T3) | from the plan | build when a datasheet appears | 1 day to freeze | $0 until scored |
| 9 | Serving-level suite | from the plan | later | about 1 week | inside the H100 and H200 lines |
| 10 | B300 and a burst runner | from the plan | blocked by the torch arch list | 3 to 5 days | inside the B300 line |
| 11 | Research-intake workflow | from the plan (S16) | build after `v0.1.0` | 2 to 3 days | no GPU, no rented money |
| 12 | A `chipcast verify` command | new suggestion | build | 0.5 to 1 day | $0 |
| 13 | Missing commands and friendly errors | new suggestion | build | 1 day | $0 |
| 14 | Open the repository to other authors | new suggestion | decide first | 0.5 day | $0 |
| 15 | A docs check in the gate | new suggestion | optional | 0.5 day | $0 |
| 16 | A ranking predictor (B6) | from the plan | **contradicted, do not build** | none | none |
| 17 | Cycle-level and multi-node simulators | from the plan | stays research-further | none | none |

## 1. Freeze target-chip predictions before any rental (new suggestion)

`chipcast freeze --chip h100_sxm` already works. It predicted 55 records and stamped them in a sandbox clone on 18 Nov 2026. A freeze made today is held to the plan's rule "frozen before the run" for any rental that follows, whenever it happens.
- Needs: nothing new for `spec_roofline`. For `wave_scaling` and `eff_transfer`, `loop.predict` must accept a source measurement from the ledger (today it refuses them).
- Supports: R13 says every freeze must be settled or reported as unsettled. Early freezes make the held-out record larger at no cost.
- Contradicts or limits: a freeze made today fixes today's predictor version. Each freeze must be reported even if the rental never happens.
- Cost: $0 (CPU). Do it for H100, H200 and B200 together, so that one rental session settles the batch.

## 2. First rented session (from the plan, S15)

- Needs: a freeze for the chip; a verified `modal app list --json` shape; a written question; at most $5.
- Supports: v3 expects provider-witnessed order (`order_witness: provider`) for every target record. Go-bar item 1 needs it.
- Contradicts or limits: the Modal image build and function have never run. Modal does not sign its answers. The retention of a stopped app's record is unknown. If no start time is readable, the records fail go-bar item 1.
- Cost: one 1200 s H100 run is estimated at $1.71 with the 1.3 safety factor.

## 3. Calibrated path on rented chips (from the plan)

Measure the target once, then predict from target-measured card fields. This is the plan's main path.
- Needs: a `calibrated` freeze mode; a predictor that reads the `measured` sub-key of the card; a calibration grid of bandwidth and GEMM shapes listed in the manifest before launch; calibration workloads kept out of the test set.
- Supports: KernelSight-LM reports 12.1% zero-shot and 3.8% after one target sweep (self-reported, retrospective). Jarmusch and Chandrasekaran (arXiv 2605.04178) report 1.31% MAE on B200 with measured bandwidths and a naive roofline above 95% error (self-reported).
- Contradicts or limits: no prospective cross-generation test exists in the plan's sweep (R3). Both numbers are the authors' own. The rules for calibration points are built (N1, N2); the predictor is not.
- Cost: development on the CPU and 4090 is $0. The sweep is one rented session per chip.

## 4. Second provider for H100 and H200 (from the plan)

- Needs: a provider reader in `witness.py` for a server-side start time; the provider string in `RENTED_PROVIDERS` (`runner_gate.py`) and `RENTED` (`settle.py`, which today lists only `modal` and `runpod`); a price with source and date; a provider-variance table.
- Supports: go-bar item 8 (two providers agree within 10% median). A post in the plan's sweep reports power-limited rented H100s (score 50).
- Contradicts or limits: a provider with no server-side job time makes records `order_witness: self`.
- Cost: inside the H100 and H200 lines, only per question.

## 5. Feature-gap probes on B200 (from the plan)

FP4 GEMM where torch supports it, else the record is `skipped`. Never faked.
- Needs: `feature_gap` class workloads (suite v0 has none); a torch build with FP4 support on `sm_100`; a separate report table.
- Supports: "Spec Sheets Are Not Kernels" shows a B300 INT8 trap (arXiv 2608.11693). The B200 microbenchmark model (arXiv 2605.04178) is a template.
- Contradicts or limits: the 4090 cannot run FP4 or `tcgen05`, so there is no zero-shot path. Rows appear only after one target sweep and never in the headline. Sources conflict on whether `ncu` works on rented B200 and B300.
- Cost: inside the B200 line ($125 a month ceiling).

## 6. Re-check published simulators on our hardware (from the plan)

The plan's weeks 3 to 4: adapters for GenZ, InferSim (H200) and AISimulate (H100, H200, B200), and a re-check of the LLMServingSim RTX 4090 claim on our own 4090. Go-bar item 9 needs one such re-check, published whether the result is good or bad.
- Needs: pinned upstream refs and licenses in `UPSTREAMS.md`; an adapter per tool that fails soft; the 4090.
- Supports: the Frontier authors measured prior serving simulators at 44.9% and 51.7% error, against 1 to 13% self-reported (arXiv 2605.21312).
- Contradicts or limits: upstream drift. The plan lists tools that were abandoned or dropped a serving stack. The plan says not to try to beat NVIDIA's own simulator with NVIDIA's own profiles.
- Cost: $0 on the 4090.

## 7. Learned efficiency term (from the plan)

- Needs: at least 200 records per tier. Today there are 55, all T0. Candidate references: PipeWeave (Apache-2.0) and an AutoTVM-style transfer cost model.
- Supports: a structured absolute-time model beat "scale by the peak ratio" in Nishizawa et al. (arXiv 2611.15032).
- Contradicts or limits: the same paper marks kernels with a calibration factor above 2.5 as not transferable (38.1% median error). A learned term fitted on 55 records of one chip would overfit.
- Cost: $0.

## 8. Spec-release prospective set, tier T3 (from the plan)

Freeze predictions for the next NVIDIA chip within 7 days of its public datasheet, then score them when the chip can be rented. Only this tier supports the word "blind".
- Needs: a card from the new datasheet with sources; a freeze; a later rental.
- Supports: the plan found no precedent. It calls this the novel part.
- Contradicts or limits: it waits on a vendor event. Any result is published, including a bad one.
- Cost: $0 to freeze. One rental session to score.

## 9. Serving-level suite (from the plan)

Qwen3-8B time to first token and time per output token under small load, on H100 and H200, after the kernel-level suite settles.
- Needs: a serving stack pinned on the rented chip; a new workload kind with a cost model and a bench; the instruction-class table.
- Supports: Vidur reports a serving search in about one CPU-hour against an estimated 42K GPU-hours of trials (arXiv 2405.05465).
- Contradicts or limits: multi-node and rack-scale claims stay out of scope.
- Cost: inside the H100 and H200 lines.

## 10. B300 and a burst runner (from the plan)

- Needs: a torch build that lists `sm_103` (the pinned 2.14.1 does not); a SkyPilot or RunPod runner with a wall-time limit and a reaper; the reaper itself (not built).
- Supports: the plan keeps a B300 line at $90 a month, with 2 to 3 sessions.
- Contradicts or limits: no B300 route exists in `config/chips.yaml`. The `sm_103` label on the B300 card is a label, not a sourced fact. One provider needs an 8-GPU minimum.
- Cost: inside the B300 line. Skip it and roll the money into B200 if the chip is out of stock.

## 11. Research-intake workflow (from the plan, S16)

An on-demand workflow, run by a maintainer, that finds new sources, dedupes them against `research/sources.jsonl`, ranks them, opens an issue (after a duplicate search) and a draft pull request, and never approves or merges. Acceptance criteria come from a CI job that reads only the diff.
- Needs: the pull-request flow (starts after `v0.1.0`), a pull-request template, a changelog, the independent review step, and the rest of the scripts. Only `dedupe.py` exists.
- Supports: no recognized practice merges machine-researched changes unread. An oracle that the author cannot edit, such as measured error on a real chip or a re-fetch of the cited page, catches a plausible wrong constant. The workflow stops after 3 open pull requests.
- Contradicts or limits: R6. Two cited pages can be wrong in the same way.
- Cost: no GPU and no rented money.

## 12. A `chipcast verify` command (new suggestion)

Let any reader check a freeze without trusting the author: manifest hash, token against the pinned root, `.ots` info, order check inputs.
- Needs: a thin command over `runner_gate.check_launch`, `witness.tsa_verify` and `ots info`.
- Supports: `python -m chipcast.runner_gate check` and `gates/check_ledger.py` already verify tokens offline. This document ran both against the real first freeze. No command is meant for readers.
- Contradicts or limits: it can only repeat what the pinned code trusts (R13).
- Cost: $0.

## 13. Missing commands and friendly errors (new suggestion)

Gaps found while documenting ([HOW-TO-USE.md](HOW-TO-USE.md) section 14): no `score`, `spend` or `ots upgrade` command; no way to store an upgraded OpenTimestamps proof on the ledger; tracebacks for an unknown chip or a missing file; a launch that books a run before it checks that `modal` imports.
- Needs: changes in `cli.py`, `loop.py` and `runners/modal_app.py`. `ledger.py` and `settle.py` are protected paths, so a reviewed change.
- Supports: go-bar item 1 needs upgraded proofs on the ledger.
- Cost: $0.

## 14. Open the repository to other authors (new suggestion)

`check_attribution` accepts only `modimorph`. A wider contributor base needs an author allowlist or a change in the rule, and a decision about the identity that approves. `check_approval` accepts only the login `modimorph`.
- Needs: a decision, then a reviewed change to `gates/` (protected).
- Supports: the stated audience is large. Evidence: both gates reject other logins today.
- Contradicts or limits: R15. Wider access widens the credential surface.
- Cost: $0.

## 15. A docs check in the gate (new suggestion)

A test that every relative link in `README.md` and `docs/` resolves, and that every Mermaid block has a valid first line. This document set was checked by hand.
- Needs: one new test file. Mermaid parsing needs `@mermaid-js/mermaid-cli`, which is a Node download; only a link check is cheap.
- Cost: $0.

## 16. A ranking predictor, B6 (from the plan): contradicted, do not build

The idea: "A is faster than B on chip X" transfers better than absolute time.
- Contradicted: Nishizawa et al. (arXiv 2611.15032, 11 Nov 2026) measured order flips across A100, H100 and GB200, caused by instruction price changes and not by noise. Their absolute-time model transferred both the times and the direction of the crossover. Yadav et al. (arXiv 2604.23466v2, Table V) show a FlashAttention-2 versus Triton order that flips between H100 or RTX PRO 6000 and B200.
- Limits: no head-to-head test of the hypothesis exists.
- What stays: rank accuracy as a diagnostic, derived from absolute predictions only, with close calls (measured gap under 10%) excluded. There is no ranking-only predictor.

## 17. Cycle-level and multi-node simulators (from the plan)

Kept in the research-further tier of the plan, not planned for v0.1. Reasons from the plan: Accel-Sim 2.0 is cycle-level, Blackwell support is experimental and the H200 traces are 208 GB; Sim-FA, ForeSight and GPU-Tile-Sim have no code in the sweep; LLMCompass targets hardware design; dPRO and SimAI need multi-node; the `tcgen05` bit-exact model gives numerics and no timing; PantheonSim gives correctness and no timing; an LLM used as an estimator scores 24 to 46% MAPE and is a weak baseline.
