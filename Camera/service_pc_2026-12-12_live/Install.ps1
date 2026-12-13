# ESP camera node update (2026-12-12): LIVE video for the "Bays" page.
# ASCII only on purpose (Cyrillic breaks when a file is copied through clipboards/messengers).
#
# Copies site_node.py + live_stream.py into C:\ESP-Camera\app (backup of the old ones in
# app\_backup-<date-time>), makes sure ffmpeg exists in C:\ESP-Camera\tools\ffmpeg (downloads the
# official build once, ~90 MB, with SHA256 check), checks the files compile (otherwise restores the
# old ones) and restarts the node. Safe to run twice.

param(
    [string]$Root = "C:\ESP-Camera",
    [string]$PythonDir = "",   # test only
    [switch]$NoRestart,        # test only
    [switch]$NoFfmpeg          # test only
)

$ErrorActionPreference = "Stop"
$App = Join-Path $Root "app"
if (-not $PythonDir) { $PythonDir = Join-Path $Root "python" }
$Py = Join-Path $PythonDir "python.exe"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Files = @("site_node.py", "live_stream.py")

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $App)) { Say "ERROR: $App not found. Is the node installed in $Root ?" Red; exit 1 }
foreach ($name in $Files) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install.ps1 - copy the whole folder." Red; exit 1 }
}
if (-not (Test-Path (Join-Path $App "site_node.py"))) { Say "ERROR: site_node.py is not installed in $App - unexpected layout, nothing changed." Red; exit 1 }

# ffmpeg first: if the download fails nothing else is touched.
if (-not $NoFfmpeg) {
    $local = Join-Path $Root "tools\ffmpeg\ffmpeg.exe"
    $found = $null
    $cmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($cmd) { $found = $cmd.Source }
    if (-not $found -and (Test-Path $local)) { $found = $local }
    if (-not $found) {
        Say "ffmpeg not found - downloading the official 'essentials' build (about 90 MB)..." Cyan
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $zipUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
        $tmp = Join-Path $env:TEMP "esp-ffmpeg"
        New-Item -ItemType Directory -Force $tmp | Out-Null
        $zip = Join-Path $tmp "ffmpeg.zip"
        Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing
        $expected = ((Invoke-WebRequest -Uri "$zipUrl.sha256" -UseBasicParsing).Content.ToString().Trim() -split "\s+")[0]
        $actual = (Get-FileHash $zip -Algorithm SHA256).Hash
        if ($expected.ToLower() -ne $actual.ToLower()) { Say "ERROR: ffmpeg archive checksum mismatch - not using it. Nothing changed." Red; exit 1 }
        Say "Checksum OK"
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $bin = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
        if (-not $bin) { Say "ERROR: ffmpeg.exe not found in the archive. Nothing changed." Red; exit 1 }
        New-Item -ItemType Directory -Force (Split-Path $local) | Out-Null
        Copy-Item $bin.FullName $local -Force
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        $found = $local
    }
    Say "ffmpeg: $found"
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $App "_backup-$stamp"
New-Item -ItemType Directory -Path $backup | Out-Null
foreach ($name in $Files) {
    if (Test-Path (Join-Path $App $name)) { Copy-Item (Join-Path $App $name) (Join-Path $backup $name) -Force }
}
Say "Backup of the old files: $backup"

function Restore() {
    foreach ($name in $Files) {
        $old = Join-Path $backup $name
        if (Test-Path $old) { Copy-Item $old (Join-Path $App $name) -Force } else { Remove-Item (Join-Path $App $name) -Force -ErrorAction SilentlyContinue }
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
Say "OK: site_node.py and live_stream.py updated and compile." Green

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
Say "To undo: copy the files from $backup back into $App (delete live_stream.py) and restart the node." Gray
