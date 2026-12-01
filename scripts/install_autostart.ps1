# One-time setup: start the AI worker automatically whenever you log in to Windows.
# Run once (no admin needed):
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# Remove later with:
#   Unregister-ScheduledTask -TaskName "MineGuardAI AI Worker" -Confirm:$false
$script = Join-Path $PSScriptRoot 'start_ai_worker.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
Register-ScheduledTask -TaskName 'MineGuardAI AI Worker' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'Runs the MineGuardAI Vyra inference worker (GPU) at logon.' -Force | Out-Null
Start-ScheduledTask -TaskName 'MineGuardAI AI Worker'
Write-Host "Installed. The AI worker now starts at every logon. Log: .freebuff\ai_worker.log"
