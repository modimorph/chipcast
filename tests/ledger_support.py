"""Fixtures for ledger, freeze and settle tests: temp repos, a fake network, a fake provider."""

from __future__ import annotations

import datetime as dt
import json
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from conftest import make_pred, measurement_dict
from tsa_fake import FakeTSA

from chipcast.freeze import FreezeResult, freeze
from chipcast.ledger import Ledger
from chipcast.schema import CalibratedFrom, Prediction, canonical_bytes, sha256_hex
from chipcast.witness import (
    SIGSTORE_CHAIN_URL,
    SIGSTORE_TSA_URL,
    CmdResult,
    app_name_for_manifest,
    tsa_stamp,
)

T0 = dt.datetime(2026, 11, 17, 12, 0, 0, tzinfo=dt.UTC)


def sh(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    import os

    p = subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return p.stdout.strip()


@pytest.fixture
def no_socket(monkeypatch):
    """Any real network connection in a test is a failure."""

    def boom(*a, **k):
        raise AssertionError("test tried to open a real network connection")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)


class FakeNet:
    """The one network interface, faked: a local TSA, a fake `ots`, a fake Modal."""

    def __init__(self, tsa: FakeTSA) -> None:
        self.tsa = tsa
        self.posts: list[str] = []
        self.gets: list[str] = []
        self.runs: list[list[str]] = []
        self.ots_fails = False
        self.tsa_fails = False
        self.modal_apps: list[dict[str, Any]] = []

    def http_post(self, url: str, data: bytes, content_type: str) -> bytes:
        self.posts.append(url)
        assert url == SIGSTORE_TSA_URL, url
        assert content_type == "application/timestamp-query"
        if self.tsa_fails:
            return b"not a timestamp response"
        return self.tsa.respond(data)

    def http_get(self, url: str) -> bytes:
        self.gets.append(url)
        assert url == SIGSTORE_CHAIN_URL, url
        return self.tsa.chain_pem()

    def run(self, argv: list[str], cwd: Path | None = None) -> CmdResult:
        self.runs.append(argv)
        if argv[:2] == ["ots", "stamp"]:
            if self.ots_fails:
                return CmdResult(1, "", "calendar unreachable")
            Path(argv[2] + ".ots").write_bytes(b"OTS-PENDING")
            return CmdResult(0, "", "")
        if argv[:2] == ["ots", "upgrade"]:
            return CmdResult(1, "", "Pending confirmation in Bitcoin blockchain")
        if argv[:3] == ["modal", "app", "list"]:
            return CmdResult(0, json.dumps(self.modal_apps), "")
        raise AssertionError(f"unexpected command {argv}")


def make_repo() -> tuple[Path, Path]:
    """A main repo with an orphan `ledger` branch, and a bare remote. Returns (repo, remote)."""
    base = Path(tempfile.mkdtemp(prefix="chipcast-test-"))
    remote, repo = base / "remote.git", base / "repo"
    remote.mkdir()
    repo.mkdir()
    sh(remote, "git", "init", "-q", "--bare", "-b", "main")
    sh(repo, "git", "init", "-q", "-b", "main")
    for k, v in (("user.name", "modimorph"), ("user.email", "t@example.invalid")):
        sh(repo, "git", "config", k, v)
    (repo / ".gitignore").write_text(".ledger/\n")
    (repo / "README.md").write_text("main\n")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", "main: scaffold")
    sh(repo, "git", "remote", "add", "origin", str(remote))
    sh(repo, "git", "switch", "-q", "--orphan", "ledger")
    (repo / "ledger").mkdir()
    (repo / "ledger" / ".keep").write_text("")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", "ledger: init")
    sh(repo, "git", "push", "-q", "origin", "main", "ledger")
    sh(repo, "git", "switch", "-q", "main")
    return repo, remote


class World:
    def __init__(self) -> None:
        self.repo, self.remote = make_repo()
        self.tsa = FakeTSA(now=T0)
        self.net = FakeNet(self.tsa)
        self.led = Ledger.open(self.repo, tsa_trust=self.tsa.trust())

    def main_log(self) -> str:
        return sh(self.repo, "git", "log", "main", "--format=%H")

    def preds(
        self, chip: str = "h100_sxm", workloads=("gemm_bf16.4096x4096x4096",), **over
    ):
        out: list[Prediction] = []
        for w in workloads:
            out.append(make_pred(chip=chip, workload_id=w, **over))
        return out

    def freeze(
        self,
        at: dt.datetime,
        preds: list[Prediction] | None = None,
        chip: str = "h100_sxm",
        calibration=(),
        calibrated_from=(),
        abstentions=(),
    ) -> FreezeResult:
        self.tsa.set_time(at)
        return freeze(
            self.led,
            self.net,
            preds if preds is not None else self.preds(chip=chip),
            "v0",
            chip,
            list(calibration),
            now=at,
            calibrated_from=[
                CalibratedFrom(run_id=r, workload_id=w) for r, w in calibrated_from
            ],
            abstentions=list(abstentions),
        )

    def app_name(self, fr) -> str:
        """The Modal app name bound to this freeze's manifest (a bogus hash if it is not there yet)."""
        p = self.led.path("ledger", "manifests", f"{fr.freeze_id}.json")
        return app_name_for_manifest(
            sha256_hex(p.read_bytes()) if p.exists() else "0" * 64
        )

    def measure(
        self,
        fr: FreezeResult,
        *,
        provider_start: dt.datetime | None,
        end: dt.datetime,
        chip: str = "h100_sxm",
        run_id: str = "run-001",
        job_id: str = "ap-123",
        values: dict[str, float] | None = None,
        claimed: str | None = None,
        provider: str = "modal",
        kernels: list[dict[str, Any]] | None = None,
        store_raw: bool = True,
        raw_stamp_at: dt.datetime | None = None,
    ) -> None:
        values = values or {"gemm_bf16.4096x4096x4096": 1.1}
        witness = claimed or ("provider" if provider_start is not None else "self")
        lines = []
        for wid, v in values.items():
            d = measurement_dict(
                run_id=run_id,
                chip=chip,
                provider=provider,
                workload_id=wid,
                value=v,
                freeze_id=fr.freeze_id,
                freeze_sha=fr.commit,
                order_witness=witness,
                provider_job={
                    "provider": provider,
                    "job_id": job_id,
                    "api": "modal app list --json",
                },
            )
            if kernels is not None:
                d["kernels"] = kernels
            lines.append(canonical_bytes(d).decode())
        blob = ("\n".join(lines) + "\n").encode()
        tmp = Path(tempfile.mkdtemp(prefix="meas-")) / f"{run_id}.jsonl"
        tmp.write_bytes(blob)
        self.tsa.set_time(end)
        tsr = tsa_stamp(self.net, tmp)
        raw = raw_tsr = None
        if provider_start is not None:
            self.net.modal_apps = [
                {
                    "App ID": job_id,
                    "description": self.app_name(fr),
                    "Created at": provider_start.isoformat(),
                },
                {"App ID": "ap-other", "Created at": "2020-01-01T00:00:00+00:00"},
            ]
            if store_raw:
                raw = self.net.run(["modal", "app", "list", "--json"]).stdout.encode()
                rtmp = tmp.with_name(f"{run_id}.provider.json")
                rtmp.write_bytes(raw)
                self.tsa.set_time(raw_stamp_at or end)
                raw_tsr = tsa_stamp(self.net, rtmp).read_bytes()
        self.led.store_measurement(chip, run_id, blob, tsr.read_bytes(), raw, raw_tsr)
        self.led.commit_and_push(f"measurement: {chip} {run_id}")
