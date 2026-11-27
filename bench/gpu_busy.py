#!/usr/bin/env python3
"""GPU-busy gate (issue #71): refuse to measure while another job uses the GPU.

A measurement taken with foreign GPU load is contaminated. Before the suite starts, this reads
`utilization.gpu` and `memory.used` of GPU 0 a few times over about two seconds. Above a limit
the result is `busy`; with `allow_busy` it is `busy_overridden` and `contaminated` is true.

    python gpu_busy.py [--allow-busy-gpu] [--allow-unchecked-gpu] [--gpu-max-util N] [--gpu-max-mem-mib N]

Prints one JSON line; exit 6 on a refusal. `run_suite.py` runs the same gate before measuring.
Stdlib only: the PC copy of `bench/` has no `chipcast` package. Limits come from the
arguments or from `CHIPCAST_GPU_MAX_UTIL` and `CHIPCAST_GPU_MAX_MEM_MIB` read on the machine
that runs the code (the PC): a variable set on the Mac does not travel over ssh.

Defaults: util <= 10 % and used memory <= 1536 MiB (1.5 GiB). A Windows desktop GPU is not at
0 MiB when idle; the 4090 host read 0 % and 431 MiB idle (DECISIONS.md, S3). Memory is the
total, because Windows (WDDM) shows no per-process memory. The limits are arguments of `gate`.

Only GPU 0 is read (the bench measures device 0); a busy second GPU is not seen.

Not checked is not idle: when `nvidia-smi` is missing, fails or prints something unreadable,
the state is `not_checked` and the message says so. Readable values read before the failure are
kept and still count: a busy sample is never erased by a later failed read. A refusal is the
default for both `busy` and `not_checked`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

EXIT_GPU_BUSY = 6
DEFAULT_MAX_UTIL = 10.0
DEFAULT_MAX_MEM_MIB = 1536.0
DEFAULT_SAMPLES = 3
DEFAULT_INTERVAL_S = 1.0
QUERY = "utilization.gpu,memory.used"


class GpuReadError(Exception):
    """The GPU state could not be read. The caller reports `not checked`."""


def smi_text() -> str:
    """The real reader: stdout of nvidia-smi. Tests pass their own function instead."""
    try:
        p = subprocess.run(
            ["nvidia-smi", f"--query-gpu={QUERY}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise GpuReadError(f"nvidia-smi failed: {type(e).__name__}") from e
    return p.stdout


def _field(text: str, hi: float | None) -> float | None:
    try:
        v = float(text)
    except ValueError:
        return None  # [N/A], a header, a unit
    ok = math.isfinite(v) and v >= 0 and (hi is None or v <= hi)
    return v if ok else None


def parse_row(text: str) -> tuple[float | None, float | None]:
    """(util %, used MiB) of the first GPU row. A field that cannot be read is None; the other
    one is kept. A row of the wrong shape gives (None, None)."""
    lines = text.strip().splitlines()
    parts = [x.strip() for x in lines[0].split(",")] if lines else []
    if len(parts) != 2:
        return None, None
    return _field(parts[0], 100.0), _field(parts[1], None)


def check_limit(name: str, v: Any, zero_ok: bool = False) -> float:
    """A limit must be a finite number above zero; nan, a negative or a string is refused."""
    bad = isinstance(v, bool) or not isinstance(v, (int, float))
    if bad or not math.isfinite(v) or v < 0 or (v == 0 and not zero_ok):
        raise ValueError(f"{name} must be a finite number above 0, got {v!r}")
    return float(v)


def _result(state, util, mem, contaminated, message, samples, gate_name=None) -> dict:
    return {
        "state": state,
        "gpu_gate": gate_name or state,
        "pre_gpu_util": util,
        "pre_mem_used_mib": mem,
        "contaminated": contaminated,
        "message": message,
        "samples": samples,
    }


def gate(
    read: Callable[[], str] = smi_text,
    *,
    n: int = DEFAULT_SAMPLES,
    interval_s: float = DEFAULT_INTERVAL_S,
    sleep: Callable[[float], None] = time.sleep,
    max_util: float = DEFAULT_MAX_UTIL,
    max_mem_mib: float = DEFAULT_MAX_MEM_MIB,
    allow_busy: bool = False,
    allow_unchecked: bool = False,
) -> dict[str, Any]:
    """Sample up to `n` times, `interval_s` apart. Every readable value is kept.

    Busy: any readable value is over a limit, even when a later read failed.
    Idle: every sample was fully read and none is over a limit. Anything else is `not_checked`.
    `read` returns the text of one nvidia-smi query; it is the only thing tests replace.
    `busy` and `not_checked` are refusals (see `refused`) unless `allow_busy` or
    `allow_unchecked` is set; `busy_overridden` is contaminated.
    """
    max_util = check_limit("max_util", max_util)
    max_mem_mib = check_limit("max_mem_mib", max_mem_mib)
    if not isinstance(n, int) or n < 1 or not interval_s >= 0:
        raise ValueError(f"need n >= 1 and interval_s >= 0, got {n!r}, {interval_s!r}")
    utils: list[float] = []
    mems: list[float] = []
    full, why_not = 0, ""
    for i in range(n):
        if i:
            sleep(interval_s)
        try:
            u, m = parse_row(read())
        except (GpuReadError, OSError, subprocess.SubprocessError, ValueError) as e:
            why_not = str(e) or type(e).__name__
            break
        utils += [] if u is None else [u]
        mems += [] if m is None else [m]
        if u is None or m is None:
            why_not = "an nvidia-smi field was unreadable (for example [N/A])"
            break
        full += 1
    util = max(utils) if utils else None
    mem = max(mems) if mems else None
    seen = f"util {util if util is not None else '?'} %, memory {mem if mem is not None else '?'} MiB"
    over = []
    if util is not None and util > max_util:
        over.append(f"util {util:g} % above limit {max_util:g} %")
    if mem is not None and mem > max_mem_mib:
        over.append(f"memory {mem:g} MiB above limit {max_mem_mib:g} MiB")
    if over:
        why = "; ".join(over) + (f"; read cut short: {why_not}" if why_not else "")
        if allow_busy:
            msg = f"GPU BUSY ({why}); running anyway (--allow-busy-gpu): lines marked contaminated"
            return _result("busy_overridden", util, mem, True, msg, full)
        msg = f"GPU BUSY ({why}); refusing to measure. --allow-busy-gpu marks the run contaminated"
        return _result("busy", util, mem, None, msg, full)
    if full == n:
        return _result(
            "idle", util, mem, False, f"GPU idle enough: {seen}, {n} samples", full
        )
    note = f"GPU load NOT CHECKED ({why_not}; {seen} before it)"
    if allow_unchecked:
        msg = (
            f"{note}; running anyway (--allow-unchecked-gpu): lines marked not_checked"
        )
        return _result(
            "not_checked_overridden", util, mem, None, msg, full, "not_checked"
        )
    msg = f"{note}; refusing to measure. --allow-unchecked-gpu runs unchecked and marks the lines"
    return _result("not_checked", util, mem, None, msg, full)


def refused(result: dict[str, Any]) -> bool:
    return result["state"] in ("busy", "not_checked")


def env_fields(result: dict[str, Any]) -> dict[str, Any]:
    """The additive `env` fields of a measurement line (schema `EnvInfo`)."""
    return {
        "pre_gpu_util": result["pre_gpu_util"],
        "pre_mem_used_mib": result["pre_mem_used_mib"],
        "gpu_gate": result["gpu_gate"],
        "contaminated": result["contaminated"],
    }


def env_limit(name: str, default: float, zero_ok: bool = False) -> float:
    """A limit from the environment. Unset gives the default; a bad value raises ValueError."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return check_limit(name, float(raw), zero_ok)
    except ValueError as e:
        raise ValueError(f"{name}={raw!r}: {e}") from e


def limit_arg(text: str) -> float:
    try:
        return check_limit("limit", float(text))
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--allow-busy-gpu", action="store_true")
    ap.add_argument("--allow-unchecked-gpu", action="store_true")
    ap.add_argument("--gpu-max-util", type=limit_arg)
    ap.add_argument("--gpu-max-mem-mib", type=limit_arg)


def gate_from_args(args: argparse.Namespace) -> dict[str, Any]:
    """Run the gate with the flags and limits of `add_arguments` (and the environment)."""
    util, mem = args.gpu_max_util, args.gpu_max_mem_mib
    return gate(
        interval_s=env_limit(
            "CHIPCAST_GPU_INTERVAL_S", DEFAULT_INTERVAL_S, zero_ok=True
        ),
        max_util=util or env_limit("CHIPCAST_GPU_MAX_UTIL", DEFAULT_MAX_UTIL),
        max_mem_mib=mem or env_limit("CHIPCAST_GPU_MAX_MEM_MIB", DEFAULT_MAX_MEM_MIB),
        allow_busy=args.allow_busy_gpu,
        allow_unchecked=args.allow_unchecked_gpu,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_arguments(ap)
    try:
        r = gate_from_args(ap.parse_args(argv))
    except ValueError as e:
        ap.error(str(e))
    print(json.dumps(r, sort_keys=True))
    print(r["message"], file=sys.stderr)
    return EXIT_GPU_BUSY if refused(r) else 0


if __name__ == "__main__":
    sys.exit(main())
