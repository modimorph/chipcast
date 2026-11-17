"""Review P2-4: a memset or elementwise kernel (class `none`) must not turn `same` into `differs`.

Fails on 56129f5 (the first test returned "differs").
"""

from chipcast.settle import observed_instr_match


def test_none_helper_kernels_next_to_a_compute_kernel_are_ignored():
    assert observed_instr_match(["mma_sync", "none"], "mma_sync") == "same"
    assert observed_instr_match(["none", "wgmma", "none"], "wgmma") == "same"


def test_a_real_difference_is_still_a_difference():
    assert observed_instr_match(["wgmma", "none"], "mma_sync") == "differs"
    assert observed_instr_match(["wgmma", "mma_sync", "none"], "wgmma") == "differs"


def test_all_none_kernels_compare_as_they_are():
    assert observed_instr_match(["none", "none"], "none") == "same"
    assert observed_instr_match(["none"], "mma_sync") == "differs"


def test_unknown_still_wins():
    assert (
        observed_instr_match(["mma_sync", "none", "unknown"], "mma_sync") == "unknown"
    )
