"""Slice preconditions (v3 S6). Fail closed: an unknown input is a failed check.

A workload is IN SLICE only if all four checks pass:
1. same instruction class on source and target (static table, cross-checked against the
   kernels traced on the source chip when we have them);
2. at least 4 full waves on the source and on the target (grid from the source trace and
   the cards' SM counts);
3. arithmetic intensity at least 2x away from the ridge point of both cards, on the same side;
4. the source median time is at least 50 microseconds.

Numbers that are NOT read from a source (UNVERIFIED, chosen to err on the safe side):
the wave estimate assumes the largest occupancy any recent SM allows (2048 threads and
32 blocks per SM, registers and shared memory ignored). That gives the smallest wave count,
so check 2 is conservative. The same table is used for source and target.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from chipcast.predictors.base import Observation
from chipcast.schema import Card, InstrClass, InstrMatch, Kernel, Workload
from chipcast.workloads import analytic, peak_field

MIN_WAVES = 4.0
RIDGE_MARGIN = 2.0
MIN_SOURCE_US = 50.0
MAX_THREADS_PER_SM = 2048
MAX_BLOCKS_PER_SM = 32

# (kind, dtype) -> {card arch label: instruction class}. Cards carry the arch label
# (`sm_103` for B300 is a label that no source read confirms, review P2-9).
_TENSOR_CORE = {
    "sm_89": "mma_sync",
    "sm_90": "wgmma",
    "sm_100": "tcgen05",
    "sm_103": "tcgen05",
}
_NO_TENSOR = {a: "none" for a in _TENSOR_CORE}
INSTR_TABLE: dict[tuple[str, str | None], dict[str, InstrClass]] = {
    ("gemm", "bf16"): _TENSOR_CORE,  # type: ignore[dict-item]
    ("gemm", "fp8"): _TENSOR_CORE,  # type: ignore[dict-item]
    ("copy", None): _NO_TENSOR,  # type: ignore[dict-item]
    ("launch", None): _NO_TENSOR,  # type: ignore[dict-item]
    # gemv and attn_decode are absent on purpose: the library picks a tensor-core or a
    # plain kernel by shape, so the class is unknown, so these never enter the slice.
}


@dataclass(frozen=True)
class CheckOutcome:
    name: str
    passed: bool
    reason: str | None  # why it failed (None when passed)


@dataclass(frozen=True)
class Preconditions:
    checks: tuple[CheckOutcome, ...]
    instr_match: InstrMatch
    expected_instr_class: (
        InstrClass | None
    )  # target class from the table (None: unknown)

    @property
    def in_slice(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def reasons(self) -> list[str]:
        return [f"{c.name}: {c.reason}" for c in self.checks if not c.passed]

    @property
    def failed(self) -> list[str]:
        return [c.name for c in self.checks if not c.passed]


def table_class(kind: str, dtype: str | None, arch: str) -> InstrClass | None:
    return INSTR_TABLE.get((kind, dtype), {}).get(arch)


def dominant_class(kernels: list[Kernel]) -> InstrClass:
    """Class of the traced kernels, ignoring non-tensor helpers (memset, elementwise).

    `unknown` when there is no trace, when any tensor kernel is `unknown`, or when
    tensor kernels of two classes appear. `none` only if every kernel is `none`.
    """
    if not kernels:
        return "unknown"
    tensor = {k.instr_class for k in kernels if k.instr_class != "none"}
    if not tensor:
        return "none"
    if len(tensor) == 1 and "unknown" not in tensor:
        return next(iter(tensor))
    return "unknown"


def _relevant_kernels(kernels: list[Kernel]) -> list[Kernel]:
    cls = dominant_class(kernels)
    if cls in ("none", "unknown"):
        return list(kernels)
    return [k for k in kernels if k.instr_class == cls]


def blocks_in_grid(k: Kernel) -> int:
    n = k.grid[0] * k.grid[1] * k.grid[2]
    if n <= 0:
        raise ValueError(f"kernel {k.name!r} has an empty or unknown grid {k.grid}")
    return n


def waves(k: Kernel, sm_count: float) -> float:
    """Lower bound on full waves (see the module note on occupancy)."""
    threads = k.block[0] * k.block[1] * k.block[2]
    if not (1 <= threads <= 1024):
        raise ValueError(f"kernel {k.name!r} has block {k.block}")
    per_sm = max(1, min(MAX_BLOCKS_PER_SM, MAX_THREADS_PER_SM // threads))
    return blocks_in_grid(k) / (sm_count * per_sm)


def ridge_flops_per_byte(card: Card, w: Workload) -> float:
    peak = getattr(card.peak_tflops, peak_field(w)).value
    bw = card.mem_bandwidth_gb_s.value
    if not isinstance(peak, int | float) or not isinstance(bw, int | float):
        raise TypeError(f"{card.chip}: peak {peak_field(w)} or bandwidth is null")
    return peak * 1e12 / (bw * 1e9)


def _sm(card: Card) -> float:
    v = card.sm_count.value
    if not isinstance(v, int | float) or isinstance(v, bool):
        raise TypeError(f"{card.chip}: sm_count is null")
    if v <= 0:
        raise ValueError(f"{card.chip}: sm_count must be positive")
    return float(v)


def _check1(w: Workload, src: Card, dst: Card, obs: Observation | None):
    s = table_class(w.kind, w.dtype, src.arch)
    d = table_class(w.kind, w.dtype, dst.arch)
    if s is None or d is None:
        raise ValueError(
            f"no instruction-class entry for ({w.kind}, {w.dtype}) on {src.arch} or {dst.arch}"
        )
    if s != d:
        return False, f"source class {s} differs from target class {d}", "differs", d
    if obs is not None and obs.kernels:
        seen = dominant_class(obs.kernels)
        if seen != s:
            return (
                False,
                f"source trace shows class {seen}, the table says {s}",
                "unknown",
                d,
            )
    return True, None, "same", d


def _check2(w: Workload, src: Card, dst: Card, obs: Observation | None):
    if obs is None or not obs.kernels:
        raise ValueError("no traced kernels for the source run")
    ks = _relevant_kernels(obs.kernels)
    worst_src = min(waves(k, _sm(src)) for k in ks)
    worst_dst = min(waves(k, _sm(dst)) for k in ks)
    if worst_src < MIN_WAVES or worst_dst < MIN_WAVES:
        return (
            False,
            f"waves {worst_src:.1f} on {src.chip}, {worst_dst:.1f} on {dst.chip}, need {MIN_WAVES:g}",
        )
    return True, None


def _check3(w: Workload, src: Card, dst: Card, obs: Observation | None):
    a = analytic(w)
    if a.bytes <= 0:
        raise ValueError("workload moves no bytes; arithmetic intensity is undefined")
    intensity = a.flops / a.bytes
    sides = []
    for card in (src, dst):
        ridge = ridge_flops_per_byte(card, w)
        if intensity >= RIDGE_MARGIN * ridge:
            sides.append("compute")
        elif intensity <= ridge / RIDGE_MARGIN:
            sides.append("memory")
        else:
            return (
                False,
                f"intensity {intensity:.1f} is within {RIDGE_MARGIN:g}x of the {card.chip} ridge {ridge:.1f}",
            )
    if sides[0] != sides[1]:
        return False, f"roof side differs: {src.chip} {sides[0]}, {dst.chip} {sides[1]}"
    return True, None


def _check4(w: Workload, src: Card, dst: Card, obs: Observation | None):
    if obs is None:
        raise ValueError("no source measurement")
    us = obs.value_ms * 1000.0
    if us < MIN_SOURCE_US:
        return False, f"source median {us:.1f} us is under {MIN_SOURCE_US:g} us"
    return True, None


def evaluate(
    w: Workload, src: Card, dst: Card, obs: Observation | None
) -> Preconditions:
    """Run the four checks. Any error in a check (null card field, no trace) fails it."""
    outcomes: list[CheckOutcome] = []
    instr_match: InstrMatch = "unknown"
    expected: InstrClass | None = None

    try:
        ok, why, instr_match, expected = _check1(w, src, dst, obs)
    except Exception as e:  # noqa: BLE001 - fail closed on anything
        ok, why = False, f"unknown input ({e})"
    outcomes.append(CheckOutcome("same_instruction_class", ok, why))

    rest: list[tuple[str, Callable]] = [
        ("many_waves", _check2),
        ("roof_side_margin", _check3),
        ("large_enough", _check4),
    ]
    for name, fn in rest:
        try:
            ok, why = fn(w, src, dst, obs)
        except Exception as e:  # noqa: BLE001
            ok, why = False, f"unknown input ({e})"
        outcomes.append(CheckOutcome(name, ok, why))
    return Preconditions(tuple(outcomes), instr_match, expected)
