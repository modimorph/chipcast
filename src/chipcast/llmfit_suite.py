"""Suite oref_h2: the 35 rows of the offload referee's stamped H2 manifest (oref.h2.v1) as `llm_decode` workloads, metrics tok_s (tg128) and pp_tok_s (pp512), each pointing at the frozen llmfit 1.1.20 files that `llmfit_estimate` reads.

Regenerate: `uv run --frozen python -m chipcast.llmfit_suite suites/oref_h2.yaml`.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from chipcast.predictors.llmfit_estimate import LLMFIT_PIN, ROOT
from chipcast.schema import Workload
from chipcast.workloads import render_v1

SUITE = "oref_h2"
H2_DIR = "research/llmfit/h2"
H2_MANIFEST_SHA256 = "7e12803db642b713b82e5e90871bef0447160d005ca65c71dad0f0de7fbffbd8"
METRICS = {"tok_s": "tg128", "pp_tok_s": "pp512"}
MEASURE = "llama.cpp b12977 {test} tok/s of the row's command in the H2 manifest row_notes (llama-bench -r 3 median; llama-server rates for moe_cache rows)"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def h2_manifest(root: Path = ROOT) -> dict:
    data = (root / H2_DIR / "manifest.json").read_bytes()
    if sha256(data) != H2_MANIFEST_SHA256:
        raise ValueError(
            "research/llmfit/h2/manifest.json is not the stamped H2 manifest"
        )
    return json.loads(data)


def h2_workloads(root: Path = ROOT) -> list[Workload]:
    m = h2_manifest(root)
    raw = sorted((root / H2_DIR / f"raw-{LLMFIT_PIN}").glob("*.json"))
    files = {sha256(p.read_bytes()): p.relative_to(root).as_posix() for p in raw}
    preds = {
        (p["row_id"], p["predictor"]["mode"]): p["raw_sha256"]
        for p in m["predictions"]
        if p["predictor"]["version"] == LLMFIT_PIN and p["metric"] == "tg128"
    }
    out = []
    for r in m["rows"]:
        rid, f, note = r["row_id"], r["flags"], m["row_notes"][r["row_id"]]
        plan, info = preds[(rid, "as_shipped")], preds[(rid, "as_shipped_info")]
        opt = {k: f[k] for k in ("n_cpu_moe", "moe_cache_mib") if f[k] is not None}
        params = {
            "model": r["model"],
            "quant": r["quant"].lower(),
            "regime": r["regime"],
            "engine": f"{r['engine']['name']} {r['engine']['version']} ({r['engine']['commit']})",
            "harness": note["harness"],
            "depth": note["depth"],
            "n_gpu_layers": f["n_gpu_layers"],
            **opt,
            "extra_flags": " ".join(f["extra"]),
            "decode_style": "ar",
            "split": r["split"],
            "llmfit_version": LLMFIT_PIN,
            "llmfit_name": r["llmfit_name"],
            "llmfit_path": "gpu" if r["regime"] == "dense" else "cpu_offload",
            "llmfit_plan": files[plan],
            "llmfit_plan_sha256": plan,
            "llmfit_info": files[info],
            "llmfit_info_sha256": info,
            "llmfit_manifest_sha256": H2_MANIFEST_SHA256,
            "family": f"llm_decode.oref_h2.{r['family']}.{r['regime']}",
        }
        for metric, test in METRICS.items():
            p = {**params, "metric": metric, "measure": MEASURE.format(test=test)}
            wid = f"{SUITE}.{rid.lower()}.{r['model']}.{metric}"
            out.append(
                Workload.model_validate(
                    {"workload_id": wid, "suite": SUITE, "kind": "llm_decode",
                     "class": "transferable", "dtype": None, "params": p}
                )
            )  # fmt: skip
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(f"suites/{SUITE}.yaml")
    target.write_text(render_v1(SUITE, h2_workloads()), encoding="utf-8")
    print(f"wrote {target} ({len(h2_workloads())} workloads)")
