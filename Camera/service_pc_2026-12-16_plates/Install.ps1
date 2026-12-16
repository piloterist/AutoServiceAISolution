# ESP camera node update (2026-12-16, plates): 2nd plate detector + search lower part of the frame first.
# ASCII only on purpose (Cyrillic breaks when a file is copied through clipboards/messengers).
#
# Copies watcher.py and vehicle_presence.py from this folder into C:\ESP-Camera\app, keeps a backup of the
# old files (app\_backup-<date-time>), checks both compile (otherwise restores the old ones) and
# restarts the node. Safe to run twice.

param(
    [string]$Root = "C:\ESP-Camera",
    [string]$PythonDir = "",   # test only
    [switch]$NoRestart         # test only
)

$ErrorActionPreference = "Stop"
$App = Join-Path $Root "app"
if (-not $PythonDir) { $PythonDir = Join-Path $Root "python" }
$Py = Join-Path $PythonDir "python.exe"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Files = @("watcher.py", "plate_pipeline.py")
$ModelName = "yolo-v9-s-608-license-plates-end2end.onnx"

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $App)) { Say "ERROR: $App not found. Is the node installed in $Root ?" Red; exit 1 }
foreach ($name in $Files) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install.ps1 - copy the whole folder." Red; exit 1 }
    if (-not (Test-Path (Join-Path $App $name))) { Say "ERROR: $name is not installed in $App - unexpected layout, nothing changed." Red; exit 1 }
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $App "_backup-$stamp"
New-Item -ItemType Directory -Path $backup | Out-Null
foreach ($name in $Files) { Copy-Item (Join-Path $App $name) (Join-Path $backup $name) -Force }
Say "Backup of the old files: $backup"

function Restore() {
    foreach ($name in $Files) { Copy-Item (Join-Path $backup $name) (Join-Path $App $name) -Force }
}

foreach ($name in $Files) { Copy-Item (Join-Path $Here $name) (Join-Path $App $name) -Force }
# The 2nd detector model (28 MB) goes next to the other models (nothing is overwritten, it is new).
$ModelsDir = Join-Path $App "models"
if (-not (Test-Path $ModelsDir)) { New-Item -ItemType Directory -Path $ModelsDir | Out-Null }
if (Test-Path (Join-Path $Here "models\$ModelName")) { Copy-Item (Join-Path $Here "models\$ModelName") (Join-Path $ModelsDir $ModelName) -Force }

$ErrorActionPreference = "Continue"
$bad = $false
foreach ($name in $Files) {
    & $Py -m py_compile (Join-Path $App $name) 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { $bad = $true }
}
$ErrorActionPreference = "Stop"
if ($bad) {
    Restore
    Say "ERROR: a new file does not compile - the old files were restored, nothing changed. Send this window to the developer." Red
    exit 1
}
Say "OK: watcher.py and plate_pipeline.py updated and compile; model copied." Green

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
Say "To undo: copy the two files from $backup back into $App and restart the node." Gray
