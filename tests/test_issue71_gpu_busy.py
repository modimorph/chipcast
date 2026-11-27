"""Issue #71: refuse to measure on a GPU that another job is using.

CPU only. A fake `nvidia-smi` function stands in (the gate takes the reader as an argument), and
the shell script is only read or dry-run. What a real busy 4090 reads is not tested here: that
needs the PC.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import gpu_busy

_REAL_GATE = gpu_busy.gate
IDLE = "0, 431\n"  # the idle read on the 4090 host (DECISIONS.md, S3): 0 %, 431 MiB
BUSY_UTIL = "97, 2100\n"
BUSY_MEM = "0, 9000\n"


def reader(*outputs):
    """A fake nvidia-smi: returns each output in turn, then repeats the last one."""
    calls = []

    def run():
        calls.append(1)
        out = outputs[min(len(calls), len(outputs)) - 1]
        if isinstance(out, Exception):
            raise out
        return out

    run.calls = calls
    return run


def gate(run, **kw):
    kw.setdefault("sleep", lambda s: None)
    return _REAL_GATE(run, **kw)


def test_idle_gpu_passes_and_records_the_highest_sample():
    r = gate(reader(IDLE, "3, 500\n", IDLE))
    assert r["state"] == "idle" and r["contaminated"] is False
    assert r["pre_gpu_util"] == 3 and r["pre_mem_used_mib"] == 500
    assert r["samples"] == 3 and not gpu_busy.refused(r)


def test_busy_util_refuses_and_says_which_limit():
    r = gate(reader(BUSY_UTIL))
    assert r["state"] == "busy" and gpu_busy.refused(r)
    assert "util 97" in r["message"] and "limit 10" in r["message"]


def test_busy_memory_alone_refuses():
    r = gate(reader(BUSY_MEM))
    assert r["state"] == "busy" and "memory 9000" in r["message"]


def test_one_busy_sample_among_idle_ones_refuses():
    r = gate(reader(IDLE, BUSY_UTIL, IDLE))
    assert r["state"] == "busy" and r["pre_gpu_util"] == 97


def test_a_value_exactly_at_the_limit_passes():
    r = gate(reader("10, 1536\n"))
    assert r["state"] == "idle"
    assert gate(reader("11, 100\n"))["state"] == "busy"
    assert gate(reader("0, 1537\n"))["state"] == "busy"


def test_limits_can_be_changed_by_argument():
    r = gate(reader("20, 3000\n"), max_util=50, max_mem_mib=4000)
    assert r["state"] == "idle"


def test_override_runs_but_marks_the_run_contaminated():
    r = gate(reader(BUSY_UTIL), allow_busy=True)
    assert r["state"] == "busy_overridden" and r["contaminated"] is True
    assert not gpu_busy.refused(r) and "contaminated" in r["message"]
    assert r["pre_gpu_util"] == 97


def test_override_on_an_idle_gpu_stays_idle_not_contaminated():
    r = gate(reader(IDLE), allow_busy=True)
    assert r["state"] == "idle" and r["contaminated"] is False


@pytest.mark.parametrize(
    "bad",
    [
        FileNotFoundError("nvidia-smi"),
        subprocess.CalledProcessError(9, "nvidia-smi"),
        subprocess.TimeoutExpired("nvidia-smi", 30),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"),
        "",
        "garbage\n",
        "[N/A], [N/A]\n",
        "5\n",
    ],
)
def test_nothing_readable_is_not_checked_and_refused_never_idle(bad):
    r = gate(reader(bad))
    assert r["state"] == "not_checked" and r["contaminated"] is None
    assert r["pre_gpu_util"] is None and r["pre_mem_used_mib"] is None
    assert "not checked" in r["message"].lower() and "idle" not in r["message"].lower()
    assert gpu_busy.refused(r) and r["gpu_gate"] == "not_checked"


@pytest.mark.parametrize("bad", ["nan, 100\n", "-3, 100\n", "150, 100\n", "10, -1\n"])
def test_one_unreadable_field_is_not_idle_but_the_other_is_kept(bad):
    r = gate(reader(bad))
    assert r["state"] == "not_checked" and gpu_busy.refused(r)
    assert (r["pre_gpu_util"] is None) != (r["pre_mem_used_mib"] is None)


def test_a_busy_sample_is_not_erased_by_a_later_failed_read():
    r = gate(reader(BUSY_UTIL, subprocess.TimeoutExpired("nvidia-smi", 30)))
    assert r["state"] == "busy" and r["pre_gpu_util"] == 97 and gpu_busy.refused(r)
    assert "read cut short" in r["message"]


def test_a_busy_field_next_to_an_na_field_is_busy():
    assert gate(reader("[N/A], 9000\n"))["state"] == "busy"
    assert gate(reader("97, [N/A]\n"))["state"] == "busy"


def test_unchecked_override_runs_and_is_recorded_as_not_checked():
    r = gate(reader(FileNotFoundError("x")), allow_unchecked=True)
    assert r["state"] == "not_checked_overridden" and not gpu_busy.refused(r)
    assert r["gpu_gate"] == "not_checked" and r["contaminated"] is None
    assert "running anyway" in r["message"]


def test_busy_beats_unchecked_override():
    r = gate(reader(BUSY_UTIL, "oops\n"), allow_unchecked=True)
    assert r["state"] == "busy" and gpu_busy.refused(r)


@pytest.mark.parametrize("v", [float("nan"), float("inf"), -1, 0, "10", None, True])
def test_bad_limits_are_refused(v):
    with pytest.raises(ValueError):
        gate(reader(IDLE), max_util=v)
    with pytest.raises(ValueError):
        gate(reader(IDLE), max_mem_mib=v)


def test_bad_sampling_arguments_are_refused():
    for kw in ({"n": 0}, {"interval_s": -1}, {"interval_s": float("nan")}):
        with pytest.raises(ValueError):
            gate(reader(IDLE), **kw)


def test_a_failure_on_the_first_read_stops_at_once_without_waiting():
    slept = []
    run = reader(FileNotFoundError("x"))
    r = gate(run, sleep=slept.append)
    assert r["state"] == "not_checked" and len(run.calls) == 1 and slept == []


def test_a_failure_on_a_later_read_is_not_checked_not_half_idle():
    r = gate(reader(IDLE, "oops\n"))
    assert r["state"] == "not_checked" and gpu_busy.refused(r)
    assert r["pre_gpu_util"] == 0 and r["samples"] == 1  # the readable value is kept


def test_samples_are_spaced_by_the_interval():
    slept = []
    gate(reader(IDLE), n=4, interval_s=0.7, sleep=slept.append)
    assert slept == [0.7, 0.7, 0.7]


def test_only_the_first_gpu_row_counts():
    r = gate(reader("0, 431\n99, 20000\n"))
    assert r["state"] == "idle"  # the bench measures device 0
