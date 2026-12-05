"""Contract for outside harnesses: the JSON Schema of a measurement line and a read-only check of a run file against a freeze."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from chipcast.ledger import Ledger
from chipcast.schema import MEAS_SCHEMA, Manifest, Measurement, Workload
from chipcast.settle import SettleError, _load_predictions

WORKLOAD_SCHEMA = "chipcast.workload/v1"

SCHEMA_FILES = {
    "measurement.schema.json": (Measurement, MEAS_SCHEMA),
    "workload.schema.json": (Workload, WORKLOAD_SCHEMA),
}

RULE_FIELDS = (
    ("provider and provider_job", "provider"),
    ("pc4090 records", "order_witness"),
    ("provider pc4090 and chip", "provider"),
    ("value must", "value"),
    ("contaminated run", "env.contaminated"),
    ("GPU load was not checked", "env.gpu_gate"),
    ("timing cuda_graph/v1 needs", "graph_calls"),
    ("graph-timed line", "timing"),
)


def schema_documents() -> dict[str, dict[str, Any]]:
    out = {}
    for name, (model, schema_id) in SCHEMA_FILES.items():
        doc = model.model_json_schema(by_alias=True)
        out[name] = {**doc, "$id": schema_id, "title": schema_id}
    return out


def render(doc: Any) -> str:
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def schema_export(out_dir: Path | None) -> str | None:
    docs = schema_documents()
    if out_dir is None:
        return render(docs)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, doc in docs.items():
        (out_dir / name).write_text(render(doc), encoding="utf-8")
    return None


def _rule_field(message: str) -> str:
    text = message.removeprefix("Value error, ")
    for prefix, field in RULE_FIELDS:
        if text.startswith(prefix):
            return field
    return "record"


def validation_failures(n: int, err: ValidationError) -> list[str]:
    out = []
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"])
        msg = " ".join(str(e["msg"]).split())
        field = loc or _rule_field(msg)
        out.append(f"line {n}: {field}: {msg}")
    return out


class FrozenRun:
    def __init__(self, repo: Path, freeze_id: str) -> None:
        self.freeze_id = freeze_id
        led = Ledger(repo)
        rel = f"ledger/manifests/{freeze_id}.json"
        path = led.path(*rel.split("/"))
        self.problems: list[str] = []
        self.sha: str | None = None
        self.chip = freeze_id.split(".")[1] if freeze_id.count(".") == 2 else None
        self.workloads: set[str] = set()
        if not path.is_file():
            self.problems.append(f"freeze: manifest {freeze_id} not found at {path}")
            return
        try:
            manifest = Manifest.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as e:
            self.problems.append(f"freeze: manifest {freeze_id} is invalid: {e}")
            return
        if manifest.freeze_id != freeze_id:
            self.problems.append(
                f"freeze: manifest names {manifest.freeze_id!r}, asked for {freeze_id!r}"
            )
        try:
            preds, file_problems = _load_predictions(led, manifest)
        except SettleError as e:
            self.problems.append(f"freeze: {e}")
            return
        self.problems.extend(f"freeze: {p}" for p in file_problems)
        self.workloads = {p.workload_id for p in preds}
        self.sha = led.commit_for_path(rel)
        if self.sha is None:
            self.problems.append(f"freeze: manifest commit for {freeze_id} not found")
        if self.chip is None:
            self.problems.append(f"freeze: {freeze_id!r} is not <suite>.<chip>.<time>")


def freeze_failures(n: int, raw: dict[str, Any], frozen: FrozenRun) -> list[str]:
    out = []
    got_id = raw.get("freeze_id")
    if got_id is not None and got_id != frozen.freeze_id:
        out.append(f"line {n}: freeze_id: {got_id!r} != {frozen.freeze_id!r}")
    got_sha = raw.get("freeze_sha")
    if got_sha is not None and frozen.sha is not None and got_sha != frozen.sha:
        out.append(f"line {n}: freeze_sha: {got_sha!r} != {frozen.sha!r}")
    wid = raw.get("workload_id")
    if wid is not None and wid not in frozen.workloads:
        out.append(f"line {n}: workload_id: {wid!r} not in freeze {frozen.freeze_id}")
    chip = raw.get("chip")
    if chip is not None and frozen.chip is not None and chip != frozen.chip:
        out.append(f"line {n}: chip: {chip!r} != freeze chip {frozen.chip!r}")
    return out


def check_run(repo: Path, file: Path, freeze_id: str) -> tuple[int, list[str]]:
    frozen = FrozenRun(repo, freeze_id)
    failures = list(frozen.problems)
    seen: dict[tuple[Any, Any], int] = {}
    count = 0
    for n, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        count += 1
        try:
            raw = json.loads(line)
        except ValueError as e:
            failures.append(f"line {n}: json: {e}")
            continue
        if not isinstance(raw, dict):
            failures.append(f"line {n}: json: a measurement line must be an object")
            continue
        try:
            Measurement.model_validate(raw)
        except ValidationError as e:
            failures.extend(validation_failures(n, e))
        failures.extend(freeze_failures(n, raw, frozen))
        key = (raw.get("run_id"), raw.get("workload_id"))
        if key in seen:
            failures.append(
                f"line {n}: duplicate: (run_id, workload_id) {key!r} repeats line {seen[key]}"
            )
        else:
            seen[key] = n
    return count, failures
