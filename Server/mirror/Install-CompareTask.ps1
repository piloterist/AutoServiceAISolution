# ESP mirror - nightly comparison task. ASCII only on purpose. Run as Administrator (Schedule-Compare.bat asks for it).
# Registers the scheduled task "ESP Mirror Compare": every day at 04:00 it runs Run-Compare.ps1 (runs under YOUR account,
# whether you are logged on or not, no password is stored). Safe to run twice. The mirror itself is not touched.

param(
    [string]$Root = "C:\ESP\mirror",
    [string]$Time = "04:00",
    [switch]$NoFirstRun
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path (Join-Path $Root "docker-compose.yml"))) { Say "ERROR: the mirror is not installed in $Root - run Install.bat first." Red; exit 1 }
Copy-Item (Join-Path $Here "Run-Compare.ps1") $Root -Force
Copy-Item (Join-Path $Here "Compare-Mirror.bat") $Root -Force -ErrorAction SilentlyContinue

$script = Join-Path $Root "Run-Compare.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Root `"$Root`""
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$me = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType S4U -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "ESP Mirror Compare" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Say "Scheduled task 'ESP Mirror Compare' registered: every day at $Time, runs as $me." Green

if (-not $NoFirstRun) {
    Say "Running the comparison once now (about a minute) ..." Cyan
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script -Root $Root
    $last = Join-Path $Root "compare_last.txt"
    if (Test-Path $last) { Say ("Result: " + (Get-Content $last -Raw).Trim()) Green }
}
Say "Results: $Root\compare_last.txt (latest), $Root\compare_last_ok.txt (last clean run), $Root\logs (full text)." Gray
Say "Remove the task: Unregister-ScheduledTask -TaskName 'ESP Mirror Compare' -Confirm:`$false" Gray
