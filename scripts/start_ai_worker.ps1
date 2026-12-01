# Starts the MineGuardAI Vyra inference worker and restarts it if it ever exits.
# Run by the "MineGuardAI AI Worker" scheduled task (see install_autostart.ps1),
# or by hand:  powershell -ExecutionPolicy Bypass -File scripts\start_ai_worker.ps1
$ErrorActionPreference = 'Continue'
$repo   = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo 'backend\.venv\Scripts\python.exe'
$worker = Join-Path $repo 'ai\inference_worker\run_worker.py'
$tokenFile = Join-Path $repo '.freebuff\ai_worker_token.tok'
$logFile = Join-Path $repo '.freebuff\ai_worker.log'

if (-not (Test-Path $python))    { Write-Error "Python venv not found: $python"; exit 1 }
if (-not (Test-Path $tokenFile)) { Write-Error "Token file not found: $tokenFile"; exit 1 }

# The token stays in the environment of this process only (never in source/git).
$env:AI_WORKER_TOKEN = (Get-Content $tokenFile -Raw).Trim()
Set-Location (Join-Path $repo 'backend')

while ($true) {
    "[{0}] starting worker" -f (Get-Date -Format s) | Out-File $logFile -Append -Encoding utf8
    & $python $worker *>> $logFile
    "[{0}] worker exited (code {1}); restarting in 5s" -f (Get-Date -Format s), $LASTEXITCODE |
        Out-File $logFile -Append -Encoding utf8
    Start-Sleep -Seconds 5
}
