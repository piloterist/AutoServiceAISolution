# Turns the video archive OFF (enabled = false in the [archive] section of bays.toml) and restarts the node.
# Recorded files and saved clips stay on the disk. ASCII only on purpose.
param([string]$Root = "C:\ESP-Camera", [switch]$NoRestart)
$ErrorActionPreference = "Stop"
$toml = Join-Path $Root "app\bays.toml"
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$text = [System.IO.File]::ReadAllText($toml, [System.Text.Encoding]::UTF8)
if ($text -notmatch '(?m)^\[archive\]') { Write-Host "No [archive] section in bays.toml - nothing to turn off." -ForegroundColor Yellow; exit 0 }
$new = [regex]::Replace($text, '(?ms)(^\[archive\].*?^enabled\s*=\s*)true', '${1}false')
if ($new -eq $text) { Write-Host "The archive is already off." -ForegroundColor Yellow; exit 0 }
[System.IO.File]::WriteAllText($toml, $new, $Utf8)
Write-Host "OK: video archive turned off in bays.toml." -ForegroundColor Green
if (-not $NoRestart) {
    $restart = Join-Path $Root "tools\restart.ps1"
    if (Test-Path $restart) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $restart }
    else { Write-Host "Restart the node by hand for the change to apply." -ForegroundColor Yellow }
}
