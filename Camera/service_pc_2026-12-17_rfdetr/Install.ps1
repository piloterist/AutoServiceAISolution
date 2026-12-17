# ESP camera node update (2026-12-17, rfdetr): plate detector fine-tuned on our own frames (RF-DETR).
# ASCII only on purpose (Cyrillic breaks when a file is copied through clipboards/messengers).
#
# Copies plate_pipeline.py, rfdetr_plate.py and the model from this folder into C:\ESP-Camera\app, keeps a backup of the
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
$Files = @("plate_pipeline.py", "rfdetr_plate.py")
$NewFiles = @("rfdetr_plate.py")  # does not exist on the PC yet
$ModelName = "rfdetr-plates.onnx"

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $App)) { Say "ERROR: $App not found. Is the node installed in $Root ?" Red; exit 1 }
foreach ($name in $Files) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install.ps1 - copy the whole folder." Red; exit 1 }
    if (($NewFiles -notcontains $name) -and -not (Test-Path (Join-Path $App $name))) { Say "ERROR: $name is not installed in $App - unexpected layout, nothing changed." Red; exit 1 }
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $App "_backup-$stamp"
New-Item -ItemType Directory -Path $backup | Out-Null
foreach ($name in $Files) { if (Test-Path (Join-Path $App $name)) { Copy-Item (Join-Path $App $name) (Join-Path $backup $name) -Force } }
Say "Backup of the old files: $backup"

function Restore() {
    foreach ($name in $Files) {
        if (Test-Path (Join-Path $backup $name)) { Copy-Item (Join-Path $backup $name) (Join-Path $App $name) -Force }
        elseif ($NewFiles -contains $name) { Remove-Item (Join-Path $App $name) -Force -ErrorAction SilentlyContinue }
    }
}

foreach ($name in $Files) { Copy-Item (Join-Path $Here $name) (Join-Path $App $name) -Force }
# The detector model (108 MB) goes next to the other models (nothing is overwritten, it is new).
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
Say "OK: plate_pipeline.py and rfdetr_plate.py updated and compile; model copied." Green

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
Say "To undo: copy the files from $backup back into $App and restart the node." Gray
