# Removes the [[camera]] block of one camera from C:\ESP-Camera\app\bays.toml (default: cam6).
# Use it when a camera code was swapped/renamed and the node still keeps the OLD ip for it.
# After removal the node treats the code as a NEW camera: it finds it by MAC in the ESP directory
# and adds a fresh block with the right ip by itself. Cameras of other codes are not touched.
# ASCII only on purpose. A backup bays.toml.bak-<date-time> is made first.
#
#   Remove-CameraBlock.ps1                 removes cam6
#   Remove-CameraBlock.ps1 -Id cam5        removes cam5

param(
    [string]$Id = "cam6",
    [string]$Root = "C:\ESP-Camera",
    [switch]$NoRestart
)

$ErrorActionPreference = "Stop"
$Bays = Join-Path $Root "app\bays.toml"
if (-not (Test-Path $Bays)) { Write-Host "ERROR: $Bays not found" -ForegroundColor Red; exit 1 }

$lines = [System.Collections.Generic.List[string]]::new()
[void]$lines.AddRange([IO.File]::ReadAllLines($Bays, [Text.Encoding]::UTF8))

$idPattern = '^\s*id\s*=\s*"' + [regex]::Escape($Id) + '"\s*(#.*)?$'
$idIndex = -1
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match $idPattern) { $idIndex = $i; break }
}
if ($idIndex -lt 0) {
    Write-Host "OK: no block with id = ""$Id"" in bays.toml. Nothing to remove." -ForegroundColor Green
    exit 0
}

# start: the nearest [[camera]] header above the id line (+ the auto-generated comment above it)
$start = $idIndex
while ($start -gt 0 -and $lines[$start].Trim() -ne "[[camera]]") { $start-- }
if ($lines[$start].Trim() -ne "[[camera]]") { Write-Host "ERROR: [[camera]] header not found above the id line" -ForegroundColor Red; exit 1 }
while ($start -gt 0 -and $lines[$start - 1].TrimStart().StartsWith("# ") -and $lines[$start - 1] -match "camera_locator|ESP") { $start-- }

# end: up to the next section header or the next auto-generated block (exclusive)
$end = $idIndex + 1
while ($end -lt $lines.Count) {
    $t = $lines[$end].Trim()
    if ($t.StartsWith("[[") -or $t.StartsWith("[") ) { break }
    if ($lines[$end] -match "camera_locator" -and $t.StartsWith("#")) { break }
    $end++
}
# drop blank lines directly before the next section so the file stays tidy
$removed = $lines.GetRange($start, $end - $start)

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = "$Bays.bak-$stamp"
Copy-Item $Bays $backup -Force
Write-Host "Backup: $backup"
Write-Host "Removing these lines:" -ForegroundColor Cyan
$removed | ForEach-Object { Write-Host ("  - " + $_) }

$lines.RemoveRange($start, $end - $start)
[IO.File]::WriteAllLines($Bays, $lines, (New-Object Text.UTF8Encoding $false))
Write-Host "OK: block of $Id removed." -ForegroundColor Green

if (-not $NoRestart) {
    $restart = Join-Path $Root "tools\restart.ps1"
    if (Test-Path $restart) {
        Write-Host "Restarting the node..." -ForegroundColor Cyan
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $restart
    } else {
        Write-Host "Restart the node by hand (shortcut 'ESP Camera - restart')." -ForegroundColor Yellow
    }
}
Write-Host "Done. The node will add $Id again by itself when it finds the camera with the MAC from the ESP directory." -ForegroundColor Green
