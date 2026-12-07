#!/usr/bin/env python3
"""Run suite v0 on the local GPU. Measurement JSONL goes to stdout, notes to stderr.

    python bench/run_suite.py --suite suites/v0.yaml --chip rtx4090 --card cards/rtx4090.yaml \
        --provider pc4090 --run-id R --freeze-id F --freeze-sha S

`--dry-run` needs no GPU and no torch: it lists every workload with its analytic cost and an
empty `kernels` list (filled at run time by an untimed torch.profiler pass).

Order per workload: timed loop (10 warm-up, 50 timed, one process run), THEN one untimed
profiler iteration for the kernel list. Profiler overhead never enters a timed number.

Smoke gate (v2 S7, runs first): if the 1 GiB copy reaches under 70% of the card bandwidth, or
the 8192 GEMM under 50% of the card's dense bf16 peak, the measurement of that workload gets
`anomaly` set, the suite stops, and the exit code is 3.

Skipped workloads (`Skip`) print `SKIP {json}` on stderr and write no measurement line.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import traceback
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common
import gpu_busy

SMOKE_COPY = "copy.1GiB"
SMOKE_GEMM = "gemm_bf16.8192x8192x8192"
SMOKE_COPY_MIN = 0.70
SMOKE_GEMM_MIN = 0.50
EXIT_SMOKE = 3
EXIT_FREEZE_ORDER = 5
EXIT_GPU_BUSY = gpu_busy.EXIT_GPU_BUSY  # 6


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_card_numbers(path: Path) -> dict[str, float]:
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {
        "bw_gb_s": float(raw["mem_bandwidth_gb_s"]["value"]),
        "bf16_tflops": float(raw["peak_tflops"]["bf16"]["value"]),
    }


def smoke_ids(workloads: list[dict[str, Any]]) -> tuple[str, str]:
    """(copy id, bf16 GEMM id) of the smoke gate. Suite v0 keeps its fixed pair. Any other suite
    uses its own largest copy and largest bf16 GEMM, so it needs no v0 id (issue #48)."""
    # Rows carry `suite`. A v0 run, or any `--only` subset of it, keeps the fixed pair, as before
    # issue #48; a subset that lacks them then checks nothing. A row without `suite` counts as v0.
    if not any(w.get("suite", "v0") != "v0" for w in workloads):
        return SMOKE_COPY, SMOKE_GEMM
    copies = [w for w in workloads if w["kind"] == "copy"]
    gemms = [w for w in workloads if w["kind"] == "gemm" and w["dtype"] == "bf16"]
    pick = lambda ws, i: max(
        ws, key=lambda w: (common.analytic(w)[i], w["workload_id"])
    )
    return (
        pick(copies, 1)["workload_id"] if copies else "",
        pick(gemms, 0)["workload_id"] if gemms else "",
    )


def smoke_verdict(
    wid: str,
    ms: float,
    w: dict[str, Any],
    card: dict[str, float],
    smoke: tuple[str, str] = (SMOKE_COPY, SMOKE_GEMM),
) -> str | None:
    """Return an anomaly text if the smoke gate fails for this workload, else None."""
    flops, nbytes = common.analytic(w)
    smoke_copy, smoke_gemm = smoke
    if wid == smoke_copy:
        got = nbytes / (ms * 1e-3) / 1e9
        need = SMOKE_COPY_MIN * card["bw_gb_s"]
        if got < need:
            return (
                f"smoke gate: {wid} reached {got:.0f} GB/s, "
                f"{got / card['bw_gb_s']:.0%} of {card['bw_gb_s']:.0f} (need {SMOKE_COPY_MIN:.0%})"
            )
    if wid == smoke_gemm:
        got = flops / (ms * 1e-3) / 1e12
        need = SMOKE_GEMM_MIN * card["bf16_tflops"]
        if got < need:
            return (
                f"smoke gate: {wid} reached {got:.1f} TFLOPS, "
                f"{got / card['bf16_tflops']:.0%} of {card['bf16_tflops']:.1f} (need {SMOKE_GEMM_MIN:.0%})"
            )
    return None


def make_measurement(
    *,
    args: argparse.Namespace,
    w: dict[str, Any],
    median_ms: float,
    q25_ms: float,
    q75_ms: float,
    kernels: list[dict[str, Any]],
    env: dict[str, Any],
    start_utc: str,
    anomaly: str | None,
    graph_calls: int | None = None,
) -> dict[str, Any]:
    """One measurement line, in the shape of `chipcast.schema.Measurement`."""
    timing = (
        {"timing": common.GRAPH_TIMING, "graph_calls": graph_calls}
        if graph_calls
        else {}
    )
    return {
        **timing,
        "schema": "chipcast.measurement/v1",
        "run_id": args.run_id,
        "chip": args.chip,
        "provider": args.provider,
        "workload_id": w["workload_id"],
        "value": median_ms,
        "iqr": [q25_ms, q75_ms],
        "iters": args.iters,
        "warmup": args.warmup,
        "freeze_id": args.freeze_id,
        "freeze_sha": args.freeze_sha,
        "start_utc_self": start_utc,
        "end_utc": utc_now(),
        "env": env,
        "anomaly": anomaly,
        "provider_job": {
            "provider": args.provider,
            "job_id": args.job_id or args.run_id,
            "api": args.api,
        },
        "kernels": kernels,
        "order_witness": "self" if args.provider == "pc4090" else "provider",
    }


def dry_run(workloads: list[dict[str, Any]]) -> None:
    for w in workloads:
        flops, nbytes = common.analytic(w)
        print(
            json.dumps(
                {
                    "workload_id": w["workload_id"],
                    "kind": w["kind"],
                    "dtype": w["dtype"],
                    "flops": flops,
                    "bytes": nbytes,
                    "kernels": [],
                    "kernels_source": "one untimed torch.profiler iteration after the timed loop",
                },
                sort_keys=True,
            )
        )
    print(f"dry run: {len(workloads)} workloads", file=sys.stderr)


def builder_for(w: dict[str, Any]):
    kind = w["kind"]
    if kind == "copy":
        import copy_bw as mod
    elif kind == "gemm":
        import gemm as mod
    elif kind == "gemv" and w.get("dtype") in ("fp8", "q8_0", "q4_k"):
        import quant_gemv as mod
    elif kind == "gemv":
        import decode_gemv as mod
    elif kind == "attn_decode":
        import attn_decode as mod
    elif kind == "launch":
        import launch as mod
    elif kind == "copy_h2d":
        import copy_h2d as mod
    else:
        raise ValueError(f"no bench module for kind {kind!r}")
    return mod.build


def loaded_env(kind: str, b: Any, median_ms: float) -> dict[str, Any]:
    if kind == "gemm":
        return common.sample_loaded_clock(b, median_ms)
    if kind == "copy_h2d":
        return common.sample_loaded_pcie(b)
    return {}


def freeze_order_guard(
    chip: str, freeze_id: str, ws: list[dict[str, Any]]
) -> str | None:
    """Refusal text unless freeze `freeze_id` covers every held-out row (#48), else None.
    With no `chipcast` package (the PC copy: no ledger) every held-out row is refused."""
    try:
        from chipcast import freeze_order as fo
    except ImportError:
        bad = [w.get("workload_id") for w in ws if common.needs_freeze(w)]
        return f"no chipcast package: held-out row {bad[0]!r} refused" if bad else None
    try:
        fo.check_rows(chip, freeze_id, ws, dt.datetime.now(dt.UTC))
    except fo.FreezeOrderError as e:
        return str(e)
    return None


def gpu_gate(args: argparse.Namespace) -> int | None:
    """The GPU-busy gate (issue #71). Exit code of a refusal, else None; the `env` fields go
    to `args.gpu_pre`. Only runs when `main` asked for it (`args.check_gpu`)."""
    if not getattr(args, "check_gpu", False):
        return None
    try:
        pre = gpu_busy.gate_from_args(args)
    except ValueError as e:
        print(f"REFUSED bad GPU gate setting: {e}", file=sys.stderr)
        return 2
    print(pre["message"], file=sys.stderr)
    if gpu_busy.refused(pre):
        return EXIT_GPU_BUSY
    args.gpu_pre = gpu_busy.env_fields(pre)
    return None


def time_row(
    args: argparse.Namespace, w: dict[str, Any], b: Any
) -> tuple[float, float, float, int | None]:
    method = getattr(args, "timing", "events")
    if method == "graph":
        return common.time_graph(b, args.warmup, args.iters)
    med, q25, q75 = common.time_cuda(b, args.warmup, args.iters)
    if method != "hybrid":
        return med, q25, q75, None
    limit = getattr(args, "hybrid_max_ms", common.HYBRID_MAX_MS)
    note = {"workload_id": w["workload_id"], "event_ms": med, "limit_ms": limit}
    out, why = (med, q25, q75, None), "event median at or over the limit"
    if med < limit and (w.get("params") or {}).get("mode") != "graph":
        try:
            out, why = common.time_graph(b, args.warmup, args.iters), ""
        except common.Skip as e:
            why = str(e)
    method_used = "events" if out[3] is None else "graph"
    print(
        "HYBRID "
        + json.dumps(
            {**note, "method": method_used, "graph_calls": out[3], "why": why}
        ),
        file=sys.stderr,
    )
    return out


def run(args: argparse.Namespace, workloads: list[dict[str, Any]]) -> int:
    refused = gpu_gate(args)
    if refused is not None:
        return refused
    card = load_card_numbers(Path(args.card))
    env = common.capture_env()
    print(
        "ENVINFO " + json.dumps(common.extra_env_info(), sort_keys=True),
        file=sys.stderr,
    )
    start = utc_now()
    # smoke workloads first, whatever the suite order is
    smoke = smoke_ids(workloads)
    order = sorted(workloads, key=lambda w: w["workload_id"] not in smoke)
    for w in order:
        wid = w["workload_id"]
        try:
            if getattr(args, "timing", "events") == "graph" and (
                (w.get("params") or {}).get("mode") == "graph"
            ):
                raise common.Skip("launch.graph is a graph replay already")
            b = builder_for(w)(w)
            med, q25, q75, k = time_row(args, w, b)
            # untimed, right after the timed loop: the SM clock while the GPU is busy
            loaded = loaded_env(w["kind"], b, med)
            kernels = common.profile_kernels(b)  # untimed, after the timed loop
        except common.Skip as e:
            print(
                "SKIP " + json.dumps({"workload_id": wid, "reason": str(e)}),
                file=sys.stderr,
            )
            continue
        except Exception as e:  # noqa: BLE001 - report which workload failed, then stop
            print(f"FAIL {wid}: {type(e).__name__}: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            return 4
        anomaly = smoke_verdict(wid, med, w, card, smoke)
        line = make_measurement(
            args=args,
            w=w,
            median_ms=med,
            q25_ms=q25,
            q75_ms=q75,
            kernels=kernels,
            env={**env, **getattr(args, "gpu_pre", {}), **loaded},
            start_utc=start,
            anomaly=anomaly,
            graph_calls=k,
        )
        print(json.dumps(line, sort_keys=True, separators=(",", ":")), flush=True)
        if anomaly:
            print(f"STOP {anomaly}", file=sys.stderr)
            return EXIT_SMOKE
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--suite", default="suites/v0.yaml")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--only", default="", help="comma-separated workload ids (development only)"
    )
    ap.add_argument("--chip")
    ap.add_argument("--card", help="cards/<chip>.yaml, for the smoke gate")
    ap.add_argument("--provider", choices=["modal", "runpod", "pc4090"])
    ap.add_argument("--run-id")
    ap.add_argument("--freeze-id")
    ap.add_argument("--freeze-sha")
    ap.add_argument("--job-id", default="")
    ap.add_argument("--api", default="local")
    ap.add_argument("--iters", type=int, default=50)
    ap.add_argument("--warmup", type=int, default=10)
    ap.add_argument(
        "--timing",
        choices=["events", "graph", "hybrid"],
        default="events",
        help=(
            "graph: K calls in one CUDA graph, replay timed by events, divided by K (#41); "
            "hybrid: events, then graph for a row whose event median is under --hybrid-max-ms"
        ),
    )
    ap.add_argument("--hybrid-max-ms", type=float, default=common.HYBRID_MAX_MS)
    gpu_busy.add_arguments(ap)  # --allow-busy-gpu, --allow-unchecked-gpu, limits (#71)
    args = ap.parse_args(argv)

    workloads = common.load_suite(Path(args.suite))
    if args.only:
        keep = set(args.only.split(","))
        workloads = [w for w in workloads if w["workload_id"] in keep]
    if args.dry_run:
        dry_run(workloads)
        return 0
    need = ["chip", "card", "provider", "run_id", "freeze_id", "freeze_sha"]
    missing = [n for n in need if not getattr(args, n)]
    if missing:
        ap.error(
            "a real run needs: "
            + ", ".join("--" + m.replace("_", "-") for m in missing)
        )
    refusal = freeze_order_guard(args.chip, args.freeze_id, workloads)
    if refusal:
        print(f"REFUSED {refusal}", file=sys.stderr)
        return EXIT_FREEZE_ORDER
    args.check_gpu = (
        True  # set here, not in run(): direct callers of run() never read the host GPU
    )
    return run(args, workloads)


if __name__ == "__main__":
    sys.exit(main())
