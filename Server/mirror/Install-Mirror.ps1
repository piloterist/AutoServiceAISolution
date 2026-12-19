# ESP local mirror - installer. ASCII only on purpose. Run as Administrator (Install.bat asks for it).
# Loads the prepared Docker images, copies the files to C:\ESP\mirror, starts the mirror and waits for the first
# database refresh. The real site and the camera node are NOT touched (the real database is only READ).
# Safe to run again: it updates the files and restarts only the mirror containers.

param(
    [string]$Root = "C:\ESP\mirror",
    [int]$WaitMinutes = 6
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

foreach ($name in @("docker-compose.yml", "refresh.sh", ".env")) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install-Mirror.ps1 - copy the whole folder." Red; exit 1 }
}
$ErrorActionPreference = "Continue"
& docker.exe info *> $null
if ($LASTEXITCODE -ne 0) { Say "ERROR: Docker is not running. Start Docker Desktop, wait for the whale icon to settle, run again." Red; exit 1 }
$ErrorActionPreference = "Stop"

$bundles = @(Get-ChildItem -Path $Here -Filter "images*.tar.gz" | Sort-Object Name)
if ($bundles.Count -eq 0) { Say "ERROR: no images*.tar.gz next to Install-Mirror.ps1 - copy the whole folder." Red; exit 1 }
foreach ($bundle in $bundles) {
    Say "Loading Docker images from $($bundle.Name) (about 1-2 minutes) ..." Cyan
    & docker.exe load -i $bundle.FullName
    if ($LASTEXITCODE -ne 0) { Say "ERROR: docker load failed for $($bundle.Name)." Red; exit 1 }
}

New-Item -ItemType Directory -Force -Path $Root, (Join-Path $Root "status"), "C:\ESP\storage" | Out-Null
foreach ($name in @("docker-compose.yml", "refresh.sh", "README.txt", "Stop-Mirror.bat", "Start-Mirror.bat", "Status-Mirror.bat", "Remove-Mirror.bat", "Compare-Mirror.bat")) {
    if (Test-Path (Join-Path $Here $name)) { Copy-Item (Join-Path $Here $name) $Root -Force }
}
Copy-Item (Join-Path $Here ".env") $Root -Force
& icacls (Join-Path $Root ".env") /inheritance:r /grant:r "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" | Out-Null
# refresh.sh must keep Unix line endings
$sh = Join-Path $Root "refresh.sh"
[IO.File]::WriteAllText($sh, ([IO.File]::ReadAllText($sh) -replace "`r`n", "`n"))

$rule = "ESP local mirror (backend 8000, LAN only)"
if (-not (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -RemoteAddress LocalSubnet -Profile Any | Out-Null
}

Say "Starting the mirror ..." Cyan
Push-Location $Root
& docker.exe compose --env-file .env up -d
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { Say "ERROR: docker compose failed." Red; exit 1 }

Say "Waiting for the first database refresh (up to $WaitMinutes minutes) ..." Cyan
$status = Join-Path $Root "status\status.json"
$deadline = (Get-Date).AddMinutes($WaitMinutes)
while ((Get-Date) -lt $deadline -and -not (Test-Path $status)) { Start-Sleep -Seconds 5 }
if (-not (Test-Path $status)) {
    Say "The first refresh did not finish in time. See: docker logs esp-mirror-refresher-1" Yellow
    exit 1
}
Say ("First refresh done: " + (Get-Content $status -Raw)) Green

Start-Sleep -Seconds 5
try {
    $r = Invoke-WebRequest -Uri "http://localhost/login" -UseBasicParsing -TimeoutSec 30
    Say "OK: http://localhost/login answers $($r.StatusCode)." Green
} catch {
    Say "The site does not answer yet (give it a minute): $($_.Exception.Message)" Yellow
}
Say ""
Say "Mirror: http://esp.local (or http://192.168.0.102). Read-only; refreshed every 10 minutes." Green
Say "Stop: Stop-Mirror.bat   Start: Start-Mirror.bat   Check: Status-Mirror.bat   Remove: Remove-Mirror.bat" Gray
