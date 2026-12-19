# ESP database backup - installer. ASCII only on purpose.
# Copies the scripts, the PostgreSQL client tools and the settings file to C:\ESP-Backup, locks the settings
# file (it holds the database password) to SYSTEM and Administrators, registers the scheduled task
# "ESP DB Backup" (every day at 03:00, runs as SYSTEM, no logon needed) and makes the first backup.
# Run it as Administrator (Install.bat asks for it). Safe to run twice.

param(
    [string]$Root = "C:\ESP-Backup",
    [string]$Time = "03:00",
    [switch]$NoTask,      # test only
    [switch]$NoFirstRun   # test only
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

foreach ($name in @("Backup-Database.ps1", "Restore-Database.ps1", "backup.env", "pgsql\bin\pg_dump.exe", "pgsql\bin\psql.exe", "pgsql\bin\pg_restore.exe")) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install.ps1 - copy the whole folder." Red; exit 1 }
}

New-Item -ItemType Directory -Force -Path $Root | Out-Null
Copy-Item (Join-Path $Here "Backup-Database.ps1") $Root -Force
Copy-Item (Join-Path $Here "Restore-Database.ps1") $Root -Force
Copy-Item (Join-Path $Here "README.txt") $Root -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $Here "pgsql") $Root -Recurse -Force
Copy-Item (Join-Path $Here "backup.env") $Root -Force

if (-not $NoTask) {
    # only SYSTEM and Administrators may read the settings (database password)
    & icacls (Join-Path $Root "backup.env") /inheritance:r /grant:r "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" | Out-Null
}
Say "Files copied to $Root" Green

if (-not $NoTask) {
    $script = Join-Path $Root "Backup-Database.ps1"
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Root `"$Root`""
    $trigger = New-ScheduledTaskTrigger -Daily -At $Time
    $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName "ESP DB Backup" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Say "Scheduled task 'ESP DB Backup' registered: every day at $Time (if the PC was off, it runs at the next start)." Green
}

if (-not $NoFirstRun) {
    Say "Making the first backup now (about a minute)..." Cyan
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "Backup-Database.ps1") -Root $Root
    if ($LASTEXITCODE -eq 0) { Say "OK: the first backup is on Yandex.Disk (Backups/db)." Green }
    else { Say "ERROR: the first backup failed, see $Root\last_error.txt and $Root\logs. Send them to the developer." Red; exit 1 }
}
Say "Logs: $Root\logs. Last success: $Root\last_ok.txt. Restore: see README.txt." Gray
