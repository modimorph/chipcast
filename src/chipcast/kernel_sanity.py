"""Kernel arch sanity flag (issues #64, #50): derived from stored kernel names, never stored."""

from __future__ import annotations

import contextlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from chipcast import freeze_order
from chipcast.cards import load_card

_TAG = re.compile(r"(?ai)(?<![a-z0-9])sm_?([1-9][0-9]{1,2})[af]?(?![a-z0-9])")
STATES = ("flagged", "matched", "untagged", "no_name")
FLAGGED, MATCHED, UNTAGGED, NO_NAME = STATES
UNREADABLE, UNKNOWN_CHIP, HELD_OUT = "unreadable", "unknown_chip", "held_out"


def arch_tags(name: str) -> set[str]:
    """Arch numbers in one kernel name: `nvjet_sm90_tst_...` -> {"90"}, `..._sm80_flash` -> {"80"}."""
    return {m.group(1) for m in _TAG.finditer(name)}


def target_arch(card_arch: str) -> str:
    """`sm_90` -> `90`. A trailing feature letter (`sm_90a`) is dropped. Anything else raises."""
    if not (m := _TAG.fullmatch(card_arch.strip())):
        raise ValueError(f"cannot read an arch number from {card_arch!r}")
    return m.group(1)


def kernel_state(names: Iterable[str], target: str) -> str:
    """One of STATES for the kernel names of one measurement line."""
    names = list(names)
    tags: set[str] = set().union(*(arch_tags(n) for n in names))
    if not tags:
        return UNTAGGED if names else NO_NAME
    return FLAGGED if tags - {target} else MATCHED


def _ok(*xs: Any) -> bool:
    return all(isinstance(x, str) and x != "" for x in xs)


def _names(ks: Any) -> list[Any]:
    """The kernel names; [None] (so: unreadable) when `kernels` is not a list of objects."""
    ok = isinstance(ks, list) and all(isinstance(k, Mapping) for k in ks)
    return [k.get("name") for k in ks] if ok else [None]


def count_lines(
    lines: Iterable[Any], archs: Mapping[str, str], skips: Counter[str]
) -> tuple[Counter[tuple[str, str]], list[tuple[str, str, str]]]:
    """Count lines by (chip, state); also return the flagged (chip, run_id, workload_id).

    `workload_id`, `run_id`, `chip` and every kernel `name` must be non-empty strings, else the line is UNREADABLE. A held-out row (`freeze_order.held`) is skipped before its kernels are read.
    """
    counts: Counter[tuple[str, str]] = Counter()
    flagged: list[tuple[str, str, str]] = []
    for ln in lines:
        if not isinstance(ln, Mapping) or not _ok(ln.get("workload_id")):
            skips[UNREADABLE] += 1
        elif freeze_order.held(ln):
            skips[HELD_OUT] += 1
        elif not _ok(ln.get("chip"), ln.get("run_id"), *_names(ln.get("kernels"))):
            skips[UNREADABLE] += 1
        elif ln["chip"] not in archs:
            skips[UNKNOWN_CHIP] += 1
        else:
            chip = ln["chip"]
            state = kernel_state(_names(ln["kernels"]), archs[chip])
            counts[(chip, state)] += 1
            if state == FLAGGED:
                flagged.append((chip, ln["run_id"], ln["workload_id"]))
    return counts, flagged


def card_archs(cards_dir: Path) -> dict[str, str]:
    """chip -> arch number. A card that cannot be read, or names another chip, is left out."""
    out: dict[str, str] = {}
    for p in sorted(cards_dir.glob("*.yaml")):
        with contextlib.suppress(Exception):
            if (c := load_card(p)).chip == p.stem:
                out[p.stem] = target_arch(c.arch)
    return out


def parse_line(text: str) -> Any:
    """One stored line as an object, or None when it is not valid JSON (or nested too deep)."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def read_jsonl_dir(root: Path) -> list[Any]:
    """Every measurement line under `root` (`<chip>/<run>.jsonl`). A bad line is one None."""
    out: list[Any] = []
    for p in sorted(root.glob("*/*.jsonl")):
        text = p.read_text(encoding="utf-8", errors="replace")
        out += [parse_line(x) for x in text.splitlines() if x]
    return out


def section(
    counts: Mapping[tuple[str, str], int], flagged: list, skips: Mapping[str, int]
) -> list[str]:
    n, k, chips = sum(counts.values()), Counter(skips), sorted({c for c, _ in counts})
    out = [
        "## Kernel sanity (flagged for review)",
        "",
        "Derived from the kernel names stored with the measurement lines. It changes no score and no score depends on it. A kernel name does not show which instructions ran.",
        "A line is flagged for review when a kernel name holds an `sm<NN>` tag that differs from the card's arch. A line with tags for two architectures is flagged.",
        "Lines with no `sm<NN>` tag were NOT checked, whatever else their names say (for example `cutlass_80_*` or `ampere_*`). No such line can be flagged by this check.",
        "",
    ]
    if not (read := n + sum(k.values())):
        return [*out, "No measurement lines were read. Nothing was checked.", ""]
    out += [
        f"Lines read: {read}. Counted: {n}. No readable card for the chip: {k[UNKNOWN_CHIP]}. Unreadable lines: {k[UNREADABLE]}. Held out (or shape unreadable), not scanned: {k[HELD_OUT]}.",
        "",
        "| chip | flagged for review | sm tag agrees with card | untagged (not checked) | no kernel name |",
        "|---|---|---|---|---|",
        *(f"| {c} | {' | '.join(str(counts[c, s]) for s in STATES)} |" for c in chips),
        "",
        f"Flagged for review: {len(flagged)}. 0 kept out of claims: no step removes a flagged line from a score yet.",
        "",
    ]
    return [*out, *(f"- {c} {r} {w}" for c, r, w in sorted(flagged)), ""]


def report_section(lines: Iterable[Any], cards_dir: Path) -> tuple[Counter, list[str]]:
    """(counts by (chip, state), section lines) for `lines` against the cards in `cards_dir`."""
    skips: Counter[str] = Counter()
    counts, flagged = count_lines(lines, card_archs(cards_dir), skips)
    return counts, section(counts, flagged, skips)
