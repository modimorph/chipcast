"""Empty-op launch latency. Host-bound, so it is a separate tier outside the headline.

One `fn()` issues 100 launches of a one-element in-place add. The reported value is the time per
launch in ms (`divisor` 100).
"""

from __future__ import annotations

from typing import Any

from common import Bench

LAUNCHES = 100


def build(w: dict[str, Any]) -> Bench:
    import torch

    x = torch.zeros(1, device="cuda")

    def run() -> Any:
        for _ in range(LAUNCHES):
            x.add_(0)

    return Bench(run, divisor=LAUNCHES)
