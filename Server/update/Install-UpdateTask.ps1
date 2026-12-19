# ESP server update - optional nightly task. ASCII only on purpose. Run as Administrator (Schedule-Update.bat asks for it).
# Registers the task "ESP Server Update": every day at 05:00 it runs Update-Server.ps1 (under YOUR account, whether you
# are logged on or not, no password stored). If the code did not change it does nothing. Safe to run twice.
param(
    [string]$Work = "C:\ESP\update",
    [string]$Time = "05:00"
)
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
New-Item -ItemType Directory -Force -Path $Work | Out-Null
Copy-Item (Join-Path $Here "Update-Server.ps1") $Work -Force
$script = Join-Path $Work "Update-Server.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$me = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType S4U -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "ESP Server Update" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Write-Host "Scheduled task 'ESP Server Update' registered: every day at $Time, runs as $me." -ForegroundColor Green
Write-Host "Result: $Work\update_last.txt (latest), $Work\update_last_ok.txt (last success), $Work\logs." -ForegroundColor Gray
Write-Host "Remove: Unregister-ScheduledTask -TaskName 'ESP Server Update' -Confirm:`$false" -ForegroundColor Gray
