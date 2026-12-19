# ESP camera node update (2026-12-16, v2): cheaper plate search + raised car in the vehicle check.
# ASCII only on purpose (Cyrillic breaks when a file is copied through clipboards/messengers).
#
# Copies watcher.py, live_stream.py, site_node.py, mirror_sink.py and turns the double write on from this folder into C:\ESP-Camera\app, keeps a backup of the
# old files (app\_backup-<date-time>), checks both compile (otherwise restores the old ones) and
# restarts the node. Safe to run twice.

param(
    [string]$Root = "C:\ESP-Camera",
    [string]$PythonDir = "",   # test only
    [string]$MirrorEnv = "C:\ESP\mirror\.env",   # where the mirror keeps its API token
    [switch]$NoRestart         # test only
)

$ErrorActionPreference = "Stop"
$App = Join-Path $Root "app"
if (-not $PythonDir) { $PythonDir = Join-Path $Root "python" }
$Py = Join-Path $PythonDir "python.exe"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Files = @("watcher.py", "live_stream.py", "site_node.py", "mirror_sink.py")
$NewFiles = @("mirror_sink.py")  # does not exist on the PC yet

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
Say "OK: node files updated and compile; double write is ON." Green

# --- double write: settings in the node's .env (the mirror token is read from the mirror's own file) ---
function Set-EnvKey([string]$file, [string]$key, [string]$value) {
    $lines = @()
    if (Test-Path $file) { $lines = @(Get-Content $file -Encoding UTF8) }
    $found = $false
    $lines = @($lines | ForEach-Object { if ($_ -match "^\s*$key\s*=") { $found = $true; "$key=$value" } else { $_ } })
    if (-not $found) { $lines += "$key=$value" }
    [IO.File]::WriteAllLines($file, [string[]]$lines, (New-Object Text.UTF8Encoding $false))  # no BOM: dotenv reads it as is
}
$mirrorEnv = $MirrorEnv
if (Test-Path $mirrorEnv) {
    $token = ((Get-Content $mirrorEnv -Encoding UTF8 | Where-Object { $_ -match '^API_TOKEN=' } | Select-Object -First 1) -replace '^API_TOKEN=', '').Trim()
    if ($token) {
        $nodeEnv = Join-Path $App ".env"
        Set-EnvKey $nodeEnv "ESP_LOCAL_STORAGE_DIR" "C:\ESP\storage"
        Set-EnvKey $nodeEnv "ESP_MIRROR_BACKEND_URL" "http://localhost:8000"
        Set-EnvKey $nodeEnv "ESP_MIRROR_API_TOKEN" $token
        Say "Double write is ON: event snapshots also go to C:\ESP\storage, live video and the fresh frame also go to the local mirror." Green
    } else { Say "WARNING: no API_TOKEN in $mirrorEnv - double write was NOT turned on." Yellow }
} else {
    Say "WARNING: the mirror is not installed on this PC ($mirrorEnv is missing) - double write was NOT turned on." Yellow
}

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
Say "To undo the double write only: run Disable-DualWrite.bat. To undo everything: copy the files from $backup back into $App (delete mirror_sink.py) and restart the node." Gray
