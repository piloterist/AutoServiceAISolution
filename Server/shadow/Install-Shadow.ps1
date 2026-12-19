# ESP shadow backend - installer. ASCII only on purpose. Run as Administrator (Install.bat asks for it).
# Loads the prepared Docker images, copies the files to C:\ESP\shadow, loads a copy of the cloud database, runs the
# migration step and starts the shadow backend (port 8100) and site (port 8180, local network only).
# The real site, the mirror and the camera node are NOT touched (the cloud database is only READ).
# Safe to run again: it reloads the shadow database from the cloud one.

param(
    [string]$Root = "C:\ESP\shadow"
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

foreach ($name in @("docker-compose.yml", "load.sh", ".env")) {
    if (-not (Test-Path (Join-Path $Here $name))) { Say "ERROR: $name is missing next to Install-Shadow.ps1 - copy the whole folder." Red; exit 1 }
}
$ErrorActionPreference = "Continue"
& docker.exe info *> $null
if ($LASTEXITCODE -ne 0) { Say "ERROR: Docker is not running. Start Docker Desktop, wait for the whale icon to settle, run again." Red; exit 1 }
$ErrorActionPreference = "Stop"

foreach ($bundle in @(Get-ChildItem -Path $Here -Filter "images*.tar.gz" | Sort-Object Name)) {
    Say "Loading Docker images from $($bundle.Name) ..." Cyan
    & docker.exe load -i $bundle.FullName
    if ($LASTEXITCODE -ne 0) { Say "ERROR: docker load failed for $($bundle.Name)." Red; exit 1 }
}

New-Item -ItemType Directory -Force -Path $Root | Out-Null
foreach ($name in @("docker-compose.yml", "load.sh", "README.txt", "Stop-Shadow.bat", "Start-Shadow.bat", "Status-Shadow.bat", "Reset-Shadow.bat", "Remove-Shadow.bat")) {
    if (Test-Path (Join-Path $Here $name)) { Copy-Item (Join-Path $Here $name) $Root -Force }
}
Copy-Item (Join-Path $Here ".env") $Root -Force
& icacls (Join-Path $Root ".env") /inheritance:r /grant:r "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" | Out-Null
$sh = Join-Path $Root "load.sh"
[IO.File]::WriteAllText($sh, ([IO.File]::ReadAllText($sh) -replace "`r`n", "`n"))

$rule = "ESP shadow (backend 8100, site 8180, LAN only)"
if (-not (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort 8100,8180 -Action Allow -RemoteAddress LocalSubnet -Profile Any | Out-Null
}

Push-Location $Root
$ErrorActionPreference = "Continue"
Say "Stopping the shadow backend and site (if they run) ..." Cyan
& docker.exe compose --env-file .env stop backend frontend 2>$null | Out-Null
Say "Starting the shadow database ..." Cyan
& docker.exe compose --env-file .env up -d postgres
if ($LASTEXITCODE -ne 0) { Pop-Location; Say "ERROR: docker compose failed." Red; exit 1 }
Say "Loading a copy of the cloud database (about a minute) ..." Cyan
& docker.exe compose --env-file .env run --rm loader
if ($LASTEXITCODE -ne 0) { Pop-Location; Say "ERROR: loading the database failed (see the text above)." Red; exit 1 }
Say "Migration step ..." Cyan
& docker.exe compose --env-file .env run --rm migrate
if ($LASTEXITCODE -ne 0) { Pop-Location; Say "ERROR: the migration step failed (see the text above) - send it to the developer." Red; exit 1 }
Say "Starting the shadow backend and site ..." Cyan
& docker.exe compose --env-file .env up -d backend frontend
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { Say "ERROR: docker compose failed." Red; exit 1 }

Start-Sleep -Seconds 10
try {
    $r = Invoke-WebRequest -Uri "http://localhost:8100/health" -UseBasicParsing -TimeoutSec 30
    Say "OK: backend answers $($r.StatusCode) on http://localhost:8100/health." Green
    $r = Invoke-WebRequest -Uri "http://localhost:8180/login" -UseBasicParsing -TimeoutSec 30
    Say "OK: site answers $($r.StatusCode) on http://localhost:8180/login." Green
} catch {
    Say "Does not answer yet (give it a minute, then run Status-Shadow.bat): $($_.Exception.Message)" Yellow
}
Say ""
Say "Shadow site: http://esp.local:8180 (or http://192.168.0.102:8180). Your usual login works (the users come with the copy)." Green
Say "It is a REHEARSAL: changes made there are lost on reload (Reset-Shadow.bat); calls, 1C and transcription do not run." Gray
