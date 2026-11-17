"""S10: replay.py re-predicts settled workloads with head and base code."""

from __future__ import annotations

import datetime as dt

import pytest
import replay
from gate_support import ROOT, GateRepo
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


def tree_files() -> dict[str, str]:
    files = {}
    for top in ("src", "cards", "suites"):
        for p in (ROOT / top).rglob("*"):
            if (
                p.is_file()
                and "__pycache__" not in p.parts
                and p.suffix in (".py", ".yaml")
            ):
                files[p.relative_to(ROOT).as_posix()] = p.read_text()
    return files


@pytest.fixture(scope="module")
def settled():
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    return w


def run(repo: GateRepo, w: World):
    return replay.check_replay(repo.root, "base", w.led.root, "origin/ledger")


def test_no_settled_record_passes_vacuously():
    r = GateRepo(tree_files())
    problems, notes = run(r, World())
    assert problems == [] and any("vacuously" in n for n in notes)


def test_unchanged_code_replays_clean(settled):
    r = GateRepo(tree_files())
    problems, notes = run(r, settled)
    assert problems == []
    assert any("replayed 1 settled records" in n for n in notes)


def test_a_card_change_that_worsens_the_default_predictor_fails(settled):
    r = GateRepo(tree_files())
    card = (r.root / "cards" / "h100_sxm.yaml").read_text()
    assert "value: 989.5" in card
    r.write(
        "cards/h100_sxm.yaml", card.replace("value: 989.5", "value: 9895.0")
    )  # compute 10x faster
    r.commit("card change")
    problems, _ = run(r, settled)
    assert problems and "MdAPE rose" in problems[0] and "T1" in problems[0]


def test_a_card_change_that_improves_it_passes(settled):
    r = GateRepo(tree_files())
    card = (r.root / "cards" / "h100_sxm.yaml").read_text()
    r.write("cards/h100_sxm.yaml", card.replace("value: 989.5", "value: 98.95"))
    r.commit("slower peak: closer to the measured 1.1 ms")
    assert run(r, settled)[0] == []


def test_a_predictor_that_raises_fails(settled):
    r = GateRepo(tree_files())
    src = (r.root / "src/chipcast/predictors/spec_roofline.py").read_text()
    r.write(
        "src/chipcast/predictors/spec_roofline.py",
        src.replace(
            "        try:\n            point = roofline_ms",
            "        raise RuntimeError('boom')\n        try:\n            point = roofline_ms",
            1,
        ),
    )
    r.commit("broken predictor")
    problems, _ = run(r, settled)
    assert any("predictor error" in p and "RuntimeError" in p for p in problems)


def test_an_abstention_is_not_an_error(settled):
    r = GateRepo(tree_files())
    card = (r.root / "cards" / "h100_sxm.yaml").read_text()
    # a null bf16 peak makes spec_roofline abstain on the GEMM
    start = card.index("  bf16:\n    value: 989.5")
    end = card.index("  fp8:")
    r.write(
        "cards/h100_sxm.yaml",
        card[:start]
        + "  bf16:\n    value: null\n    provenance: spec\n    source: null\n    date: null\n    verified: false\n"
        + card[end:],
    )
    r.commit("null peak")
    problems, notes = run(r, settled)
    assert problems == [] and any("1 abstained" in n for n in notes)


def test_head_code_that_cannot_import_fails(settled):
    r = GateRepo(tree_files())
    r.write("src/chipcast/predictors/spec_roofline.py", "this is not python\n")
    r.commit("syntax error")
    problems, _ = run(r, settled)
    assert problems and "head code cannot replay" in problems[0]
