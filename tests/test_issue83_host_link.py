"""Host profile hosts/pc4090.yaml and the candidate predictor host_link (issue #83, WP6E)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from chipcast.hosts import host_for_chip, load_host
from chipcast.loop import HOST_PREDICTORS, LoopError, predict
from chipcast.predictors.host_link import HostLink
from chipcast.prereg import PREDICTOR_NAMES
from chipcast.schema import ALLOWED_PREDICTORS, sha256_hex

REPO = Path(__file__).resolve().parents[1]
GIB = 1 << 30


def run(repo: Path, chip: str = "rtx4090", suite: str = "h2d1", names=("host_link",)):
    return predict(repo, chip, suite, names, version="t")


def small_repo(tmp_path: Path) -> Path:
    for d in ("cards", "suites", "hosts"):
        shutil.copytree(REPO / d, tmp_path / d)
    return tmp_path


def test_profile_holds_wp5_values_and_link():
    h = load_host(REPO / "hosts" / "pc4090.yaml")
    assert (h.chip, h.lane, h.link_gen, h.link_width) == ("rtx4090", "linux-wsl", 4, 8)
    assert (h.h2d_gb_s.pinned, h.h2d_gb_s.pageable) == (12.5553, 11.7028)
    assert (h.d2h_gb_s.pinned, h.d2h_gb_s.pageable) == (13.1781, 11.7063)
    assert h.provenance.run_id == "wp5-gpu-wsl-1"
    assert h.provenance.raw_sha256.startswith("546d4424")


def test_host_link_points_and_refs():
    preds, abst = run(REPO)
    assert (len(preds), abst) == (22, [])
    by = {p.workload_id: p for p in preds}
    pin = by["h2d1.copy_h2d.pinned.1024MiB"]
    page = by["h2d1.copy_h2d.pageable.1024MiB"]
    assert pin.point == pytest.approx(GIB / 12.5553e6)
    assert page.point == pytest.approx(GIB / 11.7028e6)
    assert (pin.low, pin.high) == pytest.approx((0.75 * pin.point, 1.25 * pin.point))
    sha = sha256_hex((REPO / "hosts" / "pc4090.yaml").read_bytes())[:12]
    assert pin.inputs.dst_card.endswith(f" hosts/pc4090.yaml@{sha}")
    assert pin.transfer_mode == "zero_shot" and pin.predictor.tier == "candidate"


def test_spec_roofline_keeps_the_card_value():
    preds, _ = run(REPO, names=("spec_roofline",))
    p = next(x for x in preds if x.workload_id == "h2d1.copy_h2d.pinned.1024MiB")
    assert p.point == pytest.approx(GIB / 31.5e6)
    assert "hosts/" not in p.inputs.dst_card


def test_abstains_off_copy_h2d_and_without_profile(tmp_path):
    preds, abst = run(REPO, suite="v0")
    assert preds == [] and len(abst) == 56
    assert abst[0].reasons[0].endswith("host_link covers copy_h2d only")
    preds, abst = run(REPO, chip="h100_sxm")
    assert preds == [] and abst[0].reasons == ["no host profile for h100_sxm"]
    assert host_for_chip(small_repo(tmp_path), "b200") is None


def test_bad_profiles_refuse(tmp_path):
    repo = small_repo(tmp_path)
    shutil.copy(repo / "hosts" / "pc4090.yaml", repo / "hosts" / "pc4090b.yaml")
    with pytest.raises(LoopError, match="host profile"):
        run(repo)
    (repo / "hosts" / "pc4090b.yaml").unlink()
    text = (repo / "hosts" / "pc4090.yaml").read_text()
    (repo / "hosts" / "pc4090.yaml").write_text(
        text.replace("link_width: 8", "link_width: 3")
    )
    with pytest.raises(LoopError, match="host profile"):
        run(repo)


def test_registered_and_allowed():
    assert HOST_PREDICTORS == {"host_link": HostLink}
    assert ("host_link", "candidate") in ALLOWED_PREDICTORS
    assert "host_link" in PREDICTOR_NAMES


@pytest.mark.parametrize("script", ["pc_clone.sh", "pc_clone_wsl.sh"])
def test_runner_scripts_parse(script):
    cmd = ["/bin/bash", "-n", str(REPO / "runners" / script)]
    assert subprocess.run(cmd, check=False).returncode == 0
