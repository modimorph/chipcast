"""Issue #7 (kernel-name patterns), second half: the real H100 names as golden vectors.

The names come from the stored first real H100 run (`h100-20261120a`, Modal). Every name must map
to the class the bench recorded. The sm90 patterns typed from expectation (`nvjet_sm90`) matched
every GEMM, fp8 GEMM and GEMV kernel; no tensor-core GEMM is `unknown`. Two things are written down
here on purpose, so nobody reads them as a hit:
- the cuDNN attention kernel is a `sm80 ... flash_fprop_wmma` kernel and stays `unknown` (coverage
  loss for `attn_decode` records, never a wrong class);
- `cublasLt::splitKreduce_kernel` and the elementwise kernel are helpers (`none`).
The sm100 pattern is still not covered: it needs the first B200 run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common

FIX = json.loads(
    (ROOT / "tests" / "fixtures" / "s13" / "h100_kernel_names.json").read_text()
)
KERNELS = FIX["kernels"]


def test_the_fixture_holds_the_distinct_names_of_the_first_real_h100_run():
    assert len(KERNELS) == 36
    assert {k["instr_class"] for k in KERNELS} == {"wgmma", "none", "unknown"}


@pytest.mark.parametrize("k", KERNELS, ids=lambda k: k["name"][:60])
def test_every_real_h100_name_maps_to_the_recorded_class(k):
    assert common.classify_kernel(k["name"]) == k["instr_class"]


def test_no_tensor_core_gemm_on_the_h100_is_unknown():
    gemm = [
        k
        for k in KERNELS
        if k["example_workload"].startswith(("gemm_", "decode_gemv"))
        and "splitKreduce" not in k["name"]
    ]
    assert len(gemm) >= 30
    assert all(common.classify_kernel(k["name"]) == "wgmma" for k in gemm)
    assert all(k["name"].startswith("nvjet_sm90") for k in gemm)


def test_the_attention_kernel_stays_unknown_and_the_helpers_stay_none():
    by = {k["name"]: k["instr_class"] for k in KERNELS}
    sdpa = [n for n in by if "sdpa_sm80_flash_fprop_wmma" in n]
    assert sdpa and all(by[n] == "unknown" for n in sdpa)
    helpers = [n for n in by if "splitKreduce" in n or "elementwise" in n]
    assert helpers and all(by[n] == "none" for n in helpers)


def test_a_name_that_matches_nothing_stays_unknown():
    assert common.classify_kernel("some_new_vendor_kernel_v7") == "unknown"
