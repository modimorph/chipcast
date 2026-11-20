"""Issue #7 (kernel-name patterns): the real 4090 names as golden vectors.

The names come from the stored first real run (`rtx4090-20261118a`). Every name must map to
the class the bench recorded, no GEMM kernel may be `unknown`, and a name that matches nothing
must stay `unknown` (fail closed). The sm90 / sm100 patterns are NOT covered here: they were
typed from expectation and need the real names of the first H100 run, which do not exist yet.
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
    (ROOT / "tests" / "fixtures" / "s13" / "rtx4090_kernel_names.json").read_text()
)
KERNELS = FIX["kernels"]


def test_the_fixture_holds_the_29_distinct_names_of_the_first_real_run():
    assert len(KERNELS) == 29
    assert {k["instr_class"] for k in KERNELS} == {"mma_sync", "none"}


@pytest.mark.parametrize("k", KERNELS, ids=lambda k: k["name"][:60])
def test_every_real_4090_name_maps_to_the_recorded_class(k):
    assert common.classify_kernel(k["name"]) == k["instr_class"]


def test_no_tensor_core_gemm_on_the_4090_is_unknown():
    gemms = [k for k in KERNELS if "gemm" in k["name"].lower()]
    assert len(gemms) >= 16
    assert all(common.classify_kernel(k["name"]) == "mma_sync" for k in gemms)


def test_a_name_that_matches_nothing_stays_unknown():
    assert common.classify_kernel("some_new_vendor_kernel_v7") == "unknown"
