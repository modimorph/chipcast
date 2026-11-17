# usage: run_wsl.ps1 "<bash command>"  -> runs it in WSL Ubuntu-24.04 (default user).
# Adapted from plan40/harness/run_wsl.ps1. The System32 wsl.exe fails over SSH, so use the full path.
param([string]$cmd)
& "C:\Program Files\WSL\wsl.exe" -d Ubuntu-24.04 -- bash -lc "$cmd"
exit $LASTEXITCODE
