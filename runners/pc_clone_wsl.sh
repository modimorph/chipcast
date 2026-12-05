#!/bin/bash
# PC side of runners/pc_clone.sh, run in WSL: `setup <dir> <deps...>` builds a bare origin, a clone and its ledger worktree from <dir>/cc.bundle; `run <dir> <suite> <freeze_id> <run_id> [run_suite args]` runs one suite from that clone into <dir>/runs/<run_id>.
set -eu
CMD="${1:?setup|run}"; D="${2:?dir}"; shift 2
PY="${CHIPCAST_PY:-$HOME/plan40-sglang/bin/python}"
export PYTHONPATH="$D/repo/src:$D/site"
if [ "$CMD" = setup ]; then
  git init -q --bare "$D/origin.git"
  git -C "$D/origin.git" fetch -q "$D/cc.bundle" HEAD:refs/heads/main refs/remotes/origin/ledger:refs/heads/ledger
  git clone -q -b main "$D/origin.git" "$D/repo"
  git -C "$D/repo" worktree add -q .ledger ledger
  "$HOME/.local/bin/uv" pip install -q --python "$PY" --target "$D/site" "$@"
  "$PY" -c "import chipcast, pydantic, yaml, rfc3161_client, rapidfuzz; print('imports ok', chipcast.__file__)"
  echo "main $(git -C "$D/repo" rev-parse --short HEAD) ledger $(git -C "$D/repo/.ledger" rev-parse --short HEAD)"
  exit 0
fi
[ "$CMD" = run ] || { echo "unknown command $CMD" >&2; exit 2; }
SUITE="${1:?suite}"; FREEZE_ID="${2:?freeze_id}"; RUN_ID="${3:?run_id}"; shift 3
cd "$D/repo"
GATE=$("$PY" -m chipcast.runner_gate check --freeze-id "$FREEZE_ID" --chip rtx4090) || { echo "gate refused the run" >&2; exit 2; }
SHA=$(printf '%s' "$GATE" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["freeze_sha"])')
OUT="$D/runs/$RUN_ID"
mkdir -p "$OUT"
sha256sum bench/*.py "suites/$SUITE.yaml" cards/rtx4090.yaml > "$OUT/code.sha256"
RC=0
"$PY" bench/run_suite.py --suite "suites/$SUITE.yaml" --chip rtx4090 --card cards/rtx4090.yaml --provider pc4090 \
  --run-id "$RUN_ID" --freeze-id "$FREEZE_ID" --freeze-sha "$SHA" --api local "$@" \
  > "$OUT/measurements.jsonl" 2> "$OUT/notes.log" || RC=$?
echo "rc $RC lines $(wc -l < "$OUT/measurements.jsonl") out $OUT"
exit "$RC"
