# usage: run_wsl.ps1 "<bash command>"  -> runs it in WSL Ubuntu-24.04 (default user).
# Adapted from plan40/harness/run_wsl.ps1@2c4c5257d1ddc069f7be48d1e32f904e5b27a03c0801860bd62c8559c152ec66 (sha256; plan40 has no git commit).
# The System32 wsl.exe fails over SSH, so use the full path.
param([string]$cmd)
& "C:\Program Files\WSL\wsl.exe" -d Ubuntu-24.04 -- bash -lc "$cmd"
exit $LASTEXITCODE
