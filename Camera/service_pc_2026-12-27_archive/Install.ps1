# ESP camera node update (2026-12-27): video archive (second stream, 10 days, window 08:00-22:00, no sound).
# ASCII only on purpose (Cyrillic breaks when a file is copied through clipboards/messengers).
#
# Copies archive.py and site_node.py into C:\ESP-Camera\app (backup of the old files first), adds an
# [archive] section to bays.toml (enabled), creates the archive folder, checks everything compiles
# (otherwise restores the old files) and restarts the node. Safe to run twice (an existing [archive]
# section in bays.toml is left as it is).

param(
    [string]$Root = "C:\ESP-Camera",
    [string]$ArchiveDir = "",     # default: <Root>\archive (put it on the big disk, e.g. D:\ESP-Archive)
    [int]$MaxGb = 300,            # the archive folder never grows above this
    [int]$KeepDays = 10,
    [string]$From = "08:00",
    [string]$To = "22:00",
    [switch]$IgnoreSpace,         # install even if the disk has less free space than MaxGb + 20
    [string]$PythonDir = "",      # test only
    [switch]$NoRestart            # test only
)

$ErrorActionPreference = "Stop"
$App = Join-Path $Root "app"
if (-not $ArchiveDir) { $ArchiveDir = Join-Path $Root "archive" }
if (-not $PythonDir) { $PythonDir = Join-Path $Root "python" }
$Py = Join-Path $PythonDir "python.exe"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Files = @("archive.py", "site_node.py")
$Utf8 = New-Object System.Text.UTF8Encoding($false)

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $App)) { Say "ERROR: $App not found. Is the node installed in $Root ?" Red; exit 1 }
foreach ($name in $Files) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install.ps1 - copy the whole folder." Red; exit 1 }
}
foreach ($name in @("site_node.py", "live_stream.py", "stream_check.py", "bays.toml")) {
    if (-not (Test-Path (Join-Path $App $name))) { Say "ERROR: $name is not installed in $App - unexpected layout, nothing changed." Red; exit 1 }
}

# ffmpeg: the same places the live video looks in
$ffmpeg = $null
$candidates = @($env:ESP_FFMPEG, (Join-Path $Root "tools\ffmpeg\ffmpeg.exe"), (Join-Path $App "tools\ffmpeg\ffmpeg.exe"))
foreach ($c in $candidates) { if ($c -and (Test-Path $c)) { $ffmpeg = $c; break } }
if (-not $ffmpeg) { $cmd = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue; if ($cmd) { $ffmpeg = $cmd.Source } }
if (-not $ffmpeg) {
    $winget = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Filter "ffmpeg.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($winget) { $ffmpeg = $winget.FullName }
}
if (-not $ffmpeg) { Say "ERROR: ffmpeg.exe not found (put it into $Root\tools\ffmpeg\ - the clip recording package does that). Nothing changed." Red; exit 1 }
Say "ffmpeg: $ffmpeg"

# free space on the archive disk
$driveName = [System.IO.Path]::GetPathRoot($ArchiveDir).Substring(0, 1)
$drive = Get-PSDrive -Name $driveName -ErrorAction SilentlyContinue
if ($drive) {
    $freeGb = [math]::Round($drive.Free / 1GB, 0)
    Say "Archive folder: $ArchiveDir (disk ${driveName}: free $freeGb GB, archive limit $MaxGb GB)"
    if ($freeGb -lt ($MaxGb + 20) -and -not $IgnoreSpace) {
        Say "ERROR: disk ${driveName}: has only $freeGb GB free, need $($MaxGb + 20). Use another disk (-ArchiveDir D:\ESP-Archive) or a lower -MaxGb, or add -IgnoreSpace. Nothing changed." Red
        exit 1
    }
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $App "_backup-$stamp"
New-Item -ItemType Directory -Path $backup | Out-Null
foreach ($name in @("site_node.py", "bays.toml")) { Copy-Item (Join-Path $App $name) (Join-Path $backup $name) -Force }
if (Test-Path (Join-Path $App "archive.py")) { Copy-Item (Join-Path $App "archive.py") (Join-Path $backup "archive.py") -Force }
Say "Backup of the old files: $backup"

function Restore() {
    Copy-Item (Join-Path $backup "site_node.py") (Join-Path $App "site_node.py") -Force
    Copy-Item (Join-Path $backup "bays.toml") (Join-Path $App "bays.toml") -Force
    if (Test-Path (Join-Path $backup "archive.py")) { Copy-Item (Join-Path $backup "archive.py") (Join-Path $App "archive.py") -Force }
    else { Remove-Item (Join-Path $App "archive.py") -Force -ErrorAction SilentlyContinue }
}

foreach ($name in $Files) { Copy-Item (Join-Path $Here $name) (Join-Path $App $name) -Force }

# [archive] section of bays.toml (literal string for the path: backslashes stay as they are)
$toml = Join-Path $App "bays.toml"
$text = [System.IO.File]::ReadAllText($toml, [System.Text.Encoding]::UTF8)
if ($text -match '(?m)^\[archive\]') {
    Say "bays.toml already has an [archive] section - left as it is." Yellow
} else {
    $block = "`r`n[archive]`r`nenabled = true`r`ndir = '$ArchiveDir'`r`nfrom = `"$From`"`r`nto = `"$To`"`r`nkeep_days = $KeepDays`r`nmax_gb = $MaxGb`r`nstream_path = `"/stream2`"`r`n"
    [System.IO.File]::WriteAllText($toml, $text.TrimEnd() + "`r`n" + $block, $Utf8)
    Say "bays.toml: [archive] section added." Green
}

$ErrorActionPreference = "Continue"
$bad = $false
foreach ($name in $Files) {
    & $Py -m py_compile (Join-Path $App $name) 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { $bad = $true; Say "ERROR: $name does not compile" Red }
}
$check = "import sys`ntry:`n    import tomllib`nexcept ImportError:`n    sys.exit(0)`ntomllib.load(open(sys.argv[1], 'rb'))"
$checkFile = Join-Path $env:TEMP "esp_toml_check.py"
[System.IO.File]::WriteAllText($checkFile, $check, $Utf8)
& $Py $checkFile $toml 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { $bad = $true; Say "ERROR: bays.toml is not valid after the change" Red }
$ErrorActionPreference = "Stop"
if ($bad) {
    Restore
    Say "ERROR: the old files were restored, nothing changed. Send this window to the developer." Red
    exit 1
}
New-Item -ItemType Directory -Path $ArchiveDir -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $ArchiveDir "clips") -Force | Out-Null
Say "OK: video archive installed (files compile, bays.toml valid)." Green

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
Say "Recording starts with the next window start ($From-$To). To undo: Disable-Archive.bat (recording off, files stay)," Gray
Say "or copy the files from $backup back into $App and restart the node." Gray
