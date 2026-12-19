# Installs Google Chrome (64-bit). ASCII only. Run as Administrator (Install-Chrome.bat asks for it).
# First tries winget, then downloads the official enterprise MSI from Google and installs it silently.
$ErrorActionPreference = "Stop"
$chrome = @("C:\Program Files\Google\Chrome\Application\chrome.exe", "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")
if ($chrome | Where-Object { Test-Path $_ }) { Write-Host "Chrome is already installed." -ForegroundColor Green; exit 0 }

$ok = $false
if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
    Write-Host "Installing Chrome with winget ..." -ForegroundColor Cyan
    & winget.exe install -e --id Google.Chrome --accept-package-agreements --accept-source-agreements --silent
    $ok = [bool]($chrome | Where-Object { Test-Path $_ })
}
if (-not $ok) {
    Write-Host "winget did not work, downloading the installer from Google ..." -ForegroundColor Yellow
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $msi = Join-Path $env:TEMP "googlechromestandaloneenterprise64.msi"
    Invoke-WebRequest -Uri "https://dl.google.com/dl/chrome/install/googlechromestandaloneenterprise64.msi" -OutFile $msi -UseBasicParsing
    Start-Process msiexec.exe -ArgumentList "/i", "`"$msi`"", "/qn", "/norestart" -Wait
    Remove-Item $msi -Force -ErrorAction SilentlyContinue
    $ok = [bool]($chrome | Where-Object { Test-Path $_ })
}
if ($ok) { Write-Host "OK: Chrome is installed. Start it from the Start menu." -ForegroundColor Green }
else { Write-Host "ERROR: Chrome was not installed. Send this window to the developer." -ForegroundColor Red; exit 1 }
