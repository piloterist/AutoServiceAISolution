# ESP camera node: a plate seen weakly but big counts as "a car is in the bay".
# ASCII only on purpose (Cyrillic breaks when the file is copied through clipboards/messengers).
#
# Edits C:\ESP-Camera\app\bay_tracker.py in place (two small inserts), checks the result compiles,
# keeps a backup (bay_tracker.py.bak-<date-time>) and restarts the node. Safe to run twice.
# If the installed file is not the expected version, nothing is changed.

param(
    [string]$Root = "C:\ESP-Camera",
    [string]$PythonDir = "",   # test only
    [switch]$NoRestart         # test only
)

$ErrorActionPreference = "Stop"
$App = Join-Path $Root "app"
if (-not $PythonDir) { $PythonDir = Join-Path $Root "python" }
$Py = Join-Path $PythonDir "python.exe"
$File = Join-Path $App "bay_tracker.py"

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $File)) { Say "ERROR: $File not found. Is the node installed in $Root ?" Red; exit 1 }
$utf8 = New-Object Text.UTF8Encoding $false
$text = [IO.File]::ReadAllText($File, [Text.Encoding]::UTF8)

if ($text.Contains("presence_min_conf")) {
    Say "OK: bay_tracker.py already has this change. Nothing to do." Green
    exit 0
}

# Check this is the version we expect (it must already have the restart check and the min_conf filter).
foreach ($marker in @("startup_unverified", "self.cfg.min_conf", "approach_min_width: float = 100.0")) {
    if (-not $text.Contains($marker)) {
        Say "ERROR: the installed bay_tracker.py does not contain '$marker'. It is not the expected version - nothing changed. Send this file to the developer." Red
        exit 1
    }
}

$nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }

# 1. two new settings after the approach_min_width line
$fields = @(
    "    # A weak plate (confidence below min_conf: plate at the frame edge, car on a lift) is useless for reading,",
    "    # but means a car is there: while a parked car gives such a plate wider than presence_min_width the bay is not empty.",
    "    presence_min_conf: float = 0.20",
    "    presence_min_width: float = 100.0"
) -join $nl
$p1 = '(?m)^(    approach_min_width: float = 100\.0[^\r\n]*)(\r?\n)'
if (-not [regex]::IsMatch($text, $p1)) { Say "ERROR: settings anchor not found - nothing changed." Red; exit 1 }
$text = [regex]::Replace($text, $p1, { param($m) $m.Groups[1].Value + $m.Groups[2].Value + $fields + $m.Groups[2].Value }, 1)

# 2. the check in update()
$p2 = '(?m)^        if det is not None and det\.conf < self\.cfg\.min_conf:\r?\n            det = None\r?\n'
if (-not [regex]::IsMatch($text, $p2)) { Say "ERROR: update() anchor not found - nothing changed." Red; exit 1 }
$block = @(
    "        weak_plate = False",
    "        if det is not None and det.conf < self.cfg.min_conf:",
    "            weak_plate = (",
    "                det.conf >= self.cfg.presence_min_conf and det.width >= self.cfg.presence_min_width",
    "            )",
    "            det = None",
    "        if weak_plate and det is None and self.state == PARKED:",
    "            # Plate is weak but big: the car is in place. No exit, and the no-plate timer restarts.",
    "            self.startup_unverified = False",
    "            self.plate_absent_since = None",
    "            self.empty_checks = 0",
    "            return []"
) -join $nl
$text = [regex]::Replace($text, $p2, { param($m) $block + $nl }, 1)

# backup, write, compile check
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = "$File.bak-$stamp"
Copy-Item $File $backup -Force
Say "Backup: $backup"
[IO.File]::WriteAllText($File, $text, $utf8)

$ErrorActionPreference = "Continue"
& $Py -m py_compile $File 2>&1 | Out-Null
$code = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($code -ne 0) {
    Copy-Item $backup $File -Force
    Say "ERROR: the patched file does not compile - the backup was restored, nothing changed. Send this window to the developer." Red
    exit 1
}
Say "OK: bay_tracker.py patched and compiles." Green

if (-not $NoRestart) {
    Say "Restarting the node..." Cyan
    $restart = Join-Path $Root "tools\restart.ps1"
    if (Test-Path $restart) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $restart
    } else {
        Say "WARNING: $restart not found. Restart the node by hand (desktop shortcut 'ESP Camera - restart') for the change to apply." Yellow
    }
} else {
    Say "Restart skipped (-NoRestart)." Yellow
}
