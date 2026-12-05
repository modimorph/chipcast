#!/bin/bash
# Make a fresh chipcast clone with its ledger on the PC from a git bundle of HEAD and origin/ledger (no GitHub access or credentials on the PC), so rows that need a freeze (copy_h2d, held-out) can run there; prints the queue argv.
set -eu
NAME="${1:?usage: runners/pc_clone.sh <new-folder-name>}"
case "$NAME" in *[!A-Za-z0-9._-]*) echo "name: letters, digits, . _ - only" >&2; exit 2 ;; esac
H="$(cd "$(dirname "$0")" && pwd)"; R="$(cd "$H/.." && pwd)"
WIN="C:/cluster/chipcast-clones/$NAME"; D="/mnt/c/cluster/chipcast-clones/$NAME"
DEPS=$(grep -oE '"(rfc3161-client|rapidfuzz)==[^"]+"' "$R/pyproject.toml" | tr -d '"' | tr '\n' ' ')
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
git -C "$R" fetch -q origin ledger
git -C "$R" bundle create -q "$TMP/cc.bundle" HEAD refs/remotes/origin/ledger
ssh pc "powershell -NoProfile -Command \"if (Test-Path '$WIN') { exit 3 }; New-Item -ItemType Directory -Force '$WIN' | Out-Null\"" \
  || { echo "$WIN exists or cannot be made: pick a new name" >&2; exit 3; }
scp -q "$TMP/cc.bundle" "$H/pc_clone_wsl.sh" "$H/net_guard.ps1" "$H/run_wsl.ps1" "pc:$WIN/"
ssh pc "powershell -NoProfile -ExecutionPolicy Bypass -File $WIN/net_guard.ps1" | tr -d '\r'
[ "${PIPESTATUS[0]}" = 0 ] || { echo "net guard refused the install" >&2; exit 99; }
ssh pc "powershell -NoProfile -ExecutionPolicy Bypass -File $WIN/run_wsl.ps1 \"bash $D/pc_clone_wsl.sh setup $D $DEPS\"" | tr -d '\r'
[ "${PIPESTATUS[0]}" = 0 ] || { echo "setup failed in $WIN" >&2; exit 4; }
echo "clone ready: $D (main $(git -C "$R" rev-parse --short HEAD), ledger $(git -C "$R" rev-parse --short origin/ledger))"
echo "queue argv: [\"bash\",\"$D/pc_clone_wsl.sh\",\"run\",\"$D\",\"<suite>\",\"<freeze_id>\",\"<run_id>\"]"
