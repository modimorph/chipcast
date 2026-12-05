"""Empty-op launch latency. Host-bound, so it is a separate tier outside the headline.

One `fn()` issues 100 launches of a one-element in-place add. The reported value is the time per
launch in ms (`divisor` 100). With params `mode: graph` (`launch.graph`, issue #41) the 100 adds
are captured once in a CUDA graph and `fn()` replays it, so the value is the per-node floor.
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

    if (w.get("params") or {}).get("mode") != "graph":
        return Bench(run, divisor=LAUNCHES)
    side = torch.cuda.Stream()
    side.wait_stream(torch.cuda.current_stream())
    with torch.cuda.stream(side):
        run()
    torch.cuda.current_stream().wait_stream(side)
    g = torch.cuda.CUDAGraph()
    with torch.cuda.graph(g):
        run()
    return Bench(g.replay, divisor=LAUNCHES)
