"""Print the frozen-ready predictions of suite c4q on the RTX 4090 card (issue #41): `spec_roofline`, `kernel_floor` with the eager floor and with the graph floor, per workload, as one JSON document."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from chipcast.cards import load_card
from chipcast.predictors.kernel_floor import (
    EAGER_FLOOR_US,
    GRAPH_FLOOR_US,
    kernel_floor_ms,
    n_kernels,
)
from chipcast.predictors.spec_roofline import roofline_ms
from chipcast.workloads import analytic, c4q_workloads, family, render_v1

ROOT = Path(__file__).resolve().parents[1]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    card_path, suite_path = (
        ROOT / "cards" / "rtx4090.yaml",
        ROOT / "suites" / "c4q.yaml",
    )
    ws = c4q_workloads()
    if suite_path.read_text("utf-8") != render_v1("c4q", ws):
        print("suites/c4q.yaml differs from c4q_workloads()", file=sys.stderr)
        return 1
    card = load_card(card_path)
    cells = []
    for w in ws:
        a = analytic(w)
        cells.append(
            {
                "workload_id": w.workload_id,
                "kind": w.kind,
                "dtype": w.dtype,
                "family": family(w),
                "kernels": n_kernels(w),
                "flops": a.flops,
                "bytes": a.bytes,
                "spec_roofline_ms": roofline_ms(w, card),
                "kernel_floor_ms": kernel_floor_ms(w, card, "events"),
                "kernel_floor_graph_ms": kernel_floor_ms(w, card, "graph"),
            }
        )
    doc = {
        "schema": "chipcast.c4_predictions/v1",
        "chip": card.chip,
        "card_sha256": sha(card_path),
        "suite": "c4q",
        "suite_sha256": sha(suite_path),
        "floors_us": {"eager": EAGER_FLOOR_US, "graph": GRAPH_FLOOR_US},
        "cells": cells,
    }
    print(json.dumps(doc, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
