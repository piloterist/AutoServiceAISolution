# ESP camera node: (1) resource load log, (2) plate search over the WHOLE frame.
# ASCII only on purpose (Cyrillic breaks when the file is copied through clipboards/messengers).
#
#   Setup.ps1                  does both steps
#   Setup.ps1 -SkipMonitor     only the whole-frame search
#   Setup.ps1 -SkipFullFrame   only the load log
#
# Nothing is deleted. bays.toml is backed up first (bays.toml.bak-<date-time>).

param(
    [string]$Root = "C:\ESP-Camera",
    [string]$PythonDir = "",   # test only
    [switch]$SkipMonitor,
    [switch]$SkipFullFrame,
    [switch]$NoRestart,   # test only: do not restart the node
    [switch]$NoTask       # test only: do not create the scheduled task / start the monitor
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$App = Join-Path $Root "app"
if (-not $PythonDir) { $PythonDir = Join-Path $Root "python" }
$Py = Join-Path $PythonDir "python.exe"
$Pyw = Join-Path $PythonDir "pythonw.exe"
$Bays = Join-Path $App "bays.toml"
$Logs = Join-Path $Root "logs"

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $App)) { Say "ERROR: $App not found. Is the node installed in $Root ?" Red; exit 1 }

# ------------------------------------------------------------------ 1. whole-frame plate search
if (-not $SkipFullFrame) {
    Say "== 1/3 Plate search over the whole frame ==" Cyan
    if (-not (Test-Path $Bays)) { Say "ERROR: $Bays not found" Red; exit 1 }
    $text = [IO.File]::ReadAllText($Bays, [Text.Encoding]::UTF8)
    $pattern = '(?m)^([ \t]*detect_roi[ \t]*=[ \t]*)\[[^\]]*\]'
    $found = [regex]::Matches($text, $pattern)
    $changing = @($found | Where-Object { $_.Value -notmatch '\[\s*\]$' })
    if ($changing.Count -eq 0) {
        Say "OK: every camera already searches the whole frame (detect_roi is empty). Nothing to change." Green
        $needRestart = $false
    } else {
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $backup = "$Bays.bak-$stamp"
        Copy-Item $Bays $backup -Force
        Say "Backup: $backup"
        foreach ($m in $changing) { Say ("  was:  " + $m.Value.Trim()) }
        $new = [regex]::Replace($text, $pattern, '$1[]')
        [IO.File]::WriteAllText($Bays, $new, (New-Object Text.UTF8Encoding $false))
        Say ("OK: detect_roi cleared for {0} camera(s). Cameras with no detect_roi line already used the whole frame." -f $changing.Count) Green
        $needRestart = $true
    }
} else {
    $needRestart = $false
}

# ------------------------------------------------------------------ restart the node (needed for step 1)
if ($needRestart -and -not $NoRestart) {
    Say "== 2/3 Restarting the node ==" Cyan
    $restart = Join-Path $Root "tools\restart.ps1"
    if (Test-Path $restart) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $restart
    } else {
        Say "WARNING: $restart not found. Restart the node by hand (desktop shortcut 'ESP Camera - restart') for the change to apply." Yellow
    }
} elseif ($needRestart) {
    Say "== 2/3 Restart skipped (-NoRestart) ==" Yellow
}

# ------------------------------------------------------------------ 3. resource log
if (-not $SkipMonitor) {
    Say "== 3/3 Resource load log ==" Cyan
    if (-not (Test-Path $Py)) { Say "ERROR: $Py not found" Red; exit 1 }
    Copy-Item (Join-Path $Here "resource_monitor.py") (Join-Path $App "resource_monitor.py") -Force
    Say "Copied resource_monitor.py to $App"

    # Windows PowerShell 5.1 turns native stderr into a terminating error under "Stop": probe with "Continue".
    $ErrorActionPreference = "Continue"
    $haveMod = & $Py -c "import psutil; print('yes')" 2>$null
    $ErrorActionPreference = "Stop"
    if ($haveMod -ne "yes") {
        Say "Installing psutil (needs internet)..."
        $ErrorActionPreference = "Continue"
        & $Py -m pip install --disable-pip-version-check psutil
        $pipCode = $LASTEXITCODE
        $ErrorActionPreference = "Stop"
        if ($pipCode -ne 0) { Say "ERROR: could not install psutil. Check internet and retry." Red; exit 1 }
    } else {
        Say "psutil is already installed"
    }

    if (-not $NoTask) {
        # A scheduled task: starts at logon AND every 5 minutes (a second copy is ignored while the first
        # one runs), so the log comes back by itself if "restart node" kills it.
        $user = "$env:USERDOMAIN\$env:USERNAME"
        $action = New-ScheduledTaskAction -Execute $Pyw -Argument ('"{0}"' -f (Join-Path $App "resource_monitor.py")) -WorkingDirectory $App
        $t1 = New-ScheduledTaskTrigger -AtLogOn -User $user
        $t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        try {
            Register-ScheduledTask -TaskName "ESP Resource Log" -Action $action -Trigger @($t1, $t2) -Settings $settings -Principal $principal `
                -Description "ESP: PC load log for sizing the server" -Force | Out-Null
            Say "Scheduled task 'ESP Resource Log' created (logon + every 5 min)" Green
        } catch {
            Say ("WARNING: scheduled task was not created: " + $_.Exception.Message) Yellow
        }

        $running = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -and $_.CommandLine -like "*resource_monitor.py*" -and $_.Name -like "python*" }
        if ($running) {
            Say "Monitor is already running"
        } else {
            Start-Process -FilePath $Pyw -ArgumentList ('"{0}"' -f (Join-Path $App "resource_monitor.py")) -WorkingDirectory $App -WindowStyle Hidden
            Say "Monitor started"
        }

        Say "Waiting 40 s for the first measurements..."
        Start-Sleep -Seconds 40
        $dir = Join-Path $Logs "resources"
        $csv = Get-ChildItem $dir -Filter "resources-*.csv" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
        if ($csv) {
            Say "Log file: $($csv.FullName)" Green
            Get-Content $csv.FullName -Tail 4 | ForEach-Object { Say ("  " + $_) }
            Say "Check: node_cores must be > 0 and cameras = number of cameras. If node_cores stays 0, the node is not running." Yellow
        } else {
            Say "ERROR: no log file in $dir yet. Wait a minute and look again; if still empty, tell the developer." Red
        }
    }
}

Say "Done." Green
