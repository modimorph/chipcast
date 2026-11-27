"""Issue #71, part 3: the gpu_busy.py command line, bad limits, the pc4090.sh hook.

CPU only: fake nvidia-smi readers and a fake `uv` and `ssh`. A real busy 4090 is not tested.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ENV

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common
import gpu_busy
import run_suite

_REAL_GATE = gpu_busy.gate
IDLE = "0, 431\n"


def reader(*outputs):
    return lambda: outputs[0]


def _main_args(*extra):
    base = ["--suite", str(ROOT / "suites" / "v0.yaml"), "--chip", "rtx4090"]
    base += ["--card", str(ROOT / "cards" / "rtx4090.yaml"), "--provider", "pc4090"]
    base += ["--run-id", "R", "--freeze-id", "F", "--freeze-sha", "S"]
    return base + list(extra)


def test_run_with_a_bad_env_limit_refuses_with_exit_2(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(common, "capture_env", lambda: seen.append(1) or dict(ENV))
    monkeypatch.setattr(
        gpu_busy, "gate", lambda **k: _REAL_GATE(reader(IDLE), sleep=lambda s: 0, **k)
    )
    monkeypatch.setenv("CHIPCAST_GPU_MAX_UTIL", "nan")
    args = argparse.Namespace(
        check_gpu=True,
        allow_busy_gpu=False,
        allow_unchecked_gpu=False,
        gpu_max_util=None,
        gpu_max_mem_mib=None,
        card="x",
    )
    assert run_suite.run(args, []) == 2 and seen == []
    assert "CHIPCAST_GPU_MAX_UTIL" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["nan", "-1", "0", "abc", "inf"])
def test_main_rejects_bad_limit_arguments(monkeypatch, bad):
    monkeypatch.setattr(run_suite, "run", lambda args, ws: pytest.fail("ran"))
    for flag in ("--gpu-max-util", "--gpu-max-mem-mib"):
        with pytest.raises(SystemExit) as e:
            run_suite.main(_main_args(flag, bad))
        assert e.value.code == 2


def _fake_smi_dir(tmp_path, body):
    fake = tmp_path / "nvidia-smi"
    fake.write_text(f"#!/bin/sh\n{body}\n")
    fake.chmod(0o755)
    return {"PATH": f"{tmp_path}:/usr/bin:/bin", "CHIPCAST_GPU_INTERVAL_S": "0"}


def _cli(env, *flags):
    cmd = [sys.executable, str(ROOT / "bench" / "gpu_busy.py"), *flags]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)


def test_cli_exit_6_when_busy_and_0_with_the_override(tmp_path):
    env = _fake_smi_dir(tmp_path, "echo '97, 2100'")
    p = _cli(env)
    assert p.returncode == 6 and json.loads(p.stdout)["state"] == "busy"
    p = _cli(env, "--allow-busy-gpu")
    assert p.returncode == 0 and json.loads(p.stdout)["contaminated"] is True


def test_cli_without_nvidia_smi_refuses_unless_allowed(tmp_path):
    env = {"PATH": str(tmp_path)}  # no nvidia-smi on this path
    p = _cli(env)
    assert p.returncode == 6 and json.loads(p.stdout)["state"] == "not_checked"
    assert "NOT CHECKED" in p.stderr
    p = _cli(env, "--allow-unchecked-gpu")
    assert p.returncode == 0 and json.loads(p.stdout)["gpu_gate"] == "not_checked"


def test_cli_reads_the_limits_from_its_own_environment(tmp_path):
    env = _fake_smi_dir(tmp_path, "echo '20, 3000'")
    assert _cli(env).returncode == 6
    assert (
        _cli(
            {**env, "CHIPCAST_GPU_MAX_UTIL": "50", "CHIPCAST_GPU_MAX_MEM_MIB": "4000"}
        ).returncode
        == 0
    )
    assert _cli({**env, "CHIPCAST_GPU_MAX_UTIL": "nan"}).returncode == 2


SCRIPT = ROOT / "runners" / "pc4090.sh"


def test_script_gate_command_runs_before_any_ssh_and_refuses_with_6():
    text = SCRIPT.read_text()
    assert "CHIPCAST_GPU_GATE_CMD" in text
    assert text.index("runner_gate check") < text.index("CHIPCAST_GPU_GATE_CMD")
    assert text.index('bash -c "$CHIPCAST_GPU_GATE_CMD"') < text.index("ssh pc")
    assert "exit 6" in text


def _script(tmp_path, gate_cmd, *extra):
    """Run pc4090.sh with a fake `uv` so the freeze gate passes; no ssh is reached."""
    (tmp_path / "uv").write_text(
        '#!/bin/sh\necho \'{"freeze_sha": "abc", "app_name": "x"}\'\n'
    )
    (tmp_path / "uv").chmod(0o755)
    (tmp_path / "ssh").write_text("#!/bin/sh\necho SSH_REACHED >&2\nexit 77\n")
    (tmp_path / "ssh").chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
    if gate_cmd is not None:
        env["CHIPCAST_GPU_GATE_CMD"] = gate_cmd
    return subprocess.run(
        ["/bin/bash", str(SCRIPT), "F", "dry71-test-run", *extra],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        cwd=ROOT,
    )


def test_script_dry_run_prints_the_gate_line_and_contacts_nothing(tmp_path):
    p = _script(tmp_path, None, "--dry-run")
    assert p.returncode == 0, p.stderr
    assert "would gate GPU:" in p.stdout and "exit 6" in p.stdout
    assert "gate command: unset" in p.stdout
    assert "SSH_REACHED" not in p.stderr
    p = _script(tmp_path, "true", "--dry-run")
    assert "gate command: true" in p.stdout


def test_script_gate_command_nonzero_refuses_before_ssh(tmp_path):
    p = _script(tmp_path, "exit 3")
    assert p.returncode == 6 and "GPU gate command refused" in p.stderr
    assert "SSH_REACHED" not in p.stderr
    assert not (ROOT / "runs" / "dry71-test-run").exists()


def test_script_gate_command_zero_lets_the_run_reach_ssh(tmp_path):
    p = _script(tmp_path, "true")
    assert "SSH_REACHED" in p.stderr and p.returncode != 6
