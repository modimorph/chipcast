#!/bin/bash
# Run suite v0 on the own RTX 4090 (PC -> WSL Ubuntu-24.04).
# Adapted from plan40/harness/gpu_run.sh@76b2e15d3a2547761836e6035c8cd3fdd44bba66121daa48c511a6bd4d292715 (sha256; plan40 has no git commit;
# The owner's own code, see UPSTREAMS.md).
#
# Usage: runners/pc4090.sh <freeze_id> <run_id> [--dry-run] [-- extra run_suite.py args]
#
# Steps: (1) the launch gate: the freeze token verifies and the manifest is on origin/ledger;
# (2) the hotspot guard (net_guard.ps1); (3) copy bench/, suites/v0.yaml and cards/rtx4090.yaml
# to C:\cluster\chipcast on the PC; (4) run bench/run_suite.py inside WSL with
# ~/plan40-sglang/bin/python (read-only use, no install); (5) measurement JSONL comes back on
# stdout into runs/<run_id>/measurements.jsonl, the notes into runs/<run_id>/notes.log.
#
# Runs over 10 minutes: start this script under `nohup` on the Mac, or use
# ~/cluster/okc/tools/wsl_long.sh. Windows ends WSL when the last wsl.exe exits.
# The suite stores nothing in the ledger: `Ledger.store_measurement` does that after the run
# (S13), with the TSA token over the exact bytes of measurements.jsonl.
set -u
FREEZE_ID="${1:?freeze_id}"; RUN_ID="${2:?run_id}"; shift 2
DRY=0
if [ "${1:-}" = "--dry-run" ]; then DRY=1; shift; fi
[ "${1:-}" = "--" ] && shift
H="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$H/.." && pwd)"
OUT="$R/runs/$RUN_ID"
SUITE="${CHIPCAST_SUITE:-v0}"

# (1) the gate. A non-zero exit means: no verified freeze, so no run.
GATE=$(cd "$R" && uv run --frozen python -m chipcast.runner_gate check --freeze-id "$FREEZE_ID" --chip rtx4090) || { echo "gate refused the run" >&2; exit 2; }
FREEZE_SHA=$(printf '%s' "$GATE" | python3 -c 'import json,sys; print(json.load(sys.stdin)["freeze_sha"])') || exit 2

CMD="~/plan40-sglang/bin/python /mnt/c/cluster/chipcast/bench/run_suite.py --suite /mnt/c/cluster/chipcast/$SUITE.yaml --chip rtx4090 --card /mnt/c/cluster/chipcast/rtx4090.yaml --provider pc4090 --run-id $RUN_ID --freeze-id $FREEZE_ID --freeze-sha $FREEZE_SHA --api local $*"
if [ "$DRY" = 1 ]; then
  echo "gate ok: $GATE"
  echo "would: hotspot guard, copy bench/*.py suites/$SUITE.yaml cards/rtx4090.yaml to pc:C:/cluster/chipcast/"
  echo "would gate GPU: run_suite.py reads GPU 0 up to three times (about 2 s) on the PC and refuses with exit 6 when a value is over the limit (default util 10 %, memory 1536 MiB) or the GPU cannot be read; --allow-busy-gpu and --allow-unchecked-gpu run anyway and mark every line, which settle then does not score (issue #71); no GPU is read in a dry run"
  echo "gate command: ${CHIPCAST_GPU_GATE_CMD:-unset} (optional, owner's own guard; non-zero exit refuses with exit 6)"
  echo "would run in WSL: $CMD"
  echo "would write: $OUT/measurements.jsonl and $OUT/notes.log"
  exit 0
fi

# (1b) the owner's own GPU gate (optional, issue #71): the command in CHIPCAST_GPU_GATE_CMD, for
# example a reservation check. A non-zero exit means: no run. Unset means only the nvidia-smi
# gate inside run_suite.py applies. It runs before anything is copied.
if [ -n "${CHIPCAST_GPU_GATE_CMD:-}" ]; then
  bash -c "$CHIPCAST_GPU_GATE_CMD" || { echo "GPU gate command refused the run" >&2; exit 6; }
fi

# (2) hotspot guard: abort when the phone hotspot adapter is up or carries the default route.
ssh pc 'powershell -NoProfile -Command "New-Item -ItemType Directory -Force C:\cluster\chipcast | Out-Null"' || exit 97
scp -q "$H/net_guard.ps1" "$H/run_wsl.ps1" "pc:C:/cluster/chipcast/" || exit 98
ssh pc 'powershell -NoProfile -ExecutionPolicy Bypass -File C:\cluster\chipcast\net_guard.ps1' | tr -d '\r'
[ "${PIPESTATUS[0]}" = 0 ] || { echo "net guard refused the run" >&2; exit 99; }

# (3) copy the bench. Files are small; nothing is downloaded on the PC or the Mac.
scp -q "$R"/bench/*.py "$R/suites/$SUITE.yaml" "$R/cards/rtx4090.yaml" "pc:C:/cluster/chipcast/" || exit 98
ssh pc 'powershell -NoProfile -Command "New-Item -ItemType Directory -Force C:\cluster\chipcast\bench | Out-Null; Move-Item -Force C:\cluster\chipcast\*.py C:\cluster\chipcast\bench"' || exit 98

# (4) + (5) run in WSL (exit 6 = GPU busy, refused by run_suite.py before any measurement); stdout is the measurement JSONL, stderr the notes (SKIP, ENVINFO, STOP).
mkdir -p "$OUT"
ssh pc 'powershell -NoProfile -ExecutionPolicy Bypass -File C:\cluster\chipcast\run_wsl.ps1 "'"$CMD"'"' \
  2> "$OUT/notes.log" | tr -d '\r' > "$OUT/measurements.jsonl"
RC=${PIPESTATUS[0]}
echo "run $RUN_ID exit $RC: $(wc -l < "$OUT/measurements.jsonl") measurement lines in $OUT/measurements.jsonl"
exit "$RC"
