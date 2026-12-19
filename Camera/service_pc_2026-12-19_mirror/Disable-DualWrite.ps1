# Turns the node's double write OFF (removes its 3 settings from C:\ESP-Camera\app\.env) and restarts the node.
# ASCII only. The node then works exactly as before; the mirror keeps working from the database refresh.
$ErrorActionPreference = "Stop"
$root = "C:\ESP-Camera"
$envFile = Join-Path $root "app\.env"
if (Test-Path $envFile) {
    $lines = @(Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*(ESP_LOCAL_STORAGE_DIR|ESP_MIRROR_BACKEND_URL|ESP_MIRROR_API_TOKEN)\s*=' })
    [IO.File]::WriteAllLines($envFile, [string[]]$lines, (New-Object Text.UTF8Encoding $false))
    Write-Host "Double write settings removed." -ForegroundColor Green
}
$restart = Join-Path $root "tools\restart.ps1"
if (Test-Path $restart) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $restart } else { Write-Host "Restart the node by hand to apply." -ForegroundColor Yellow }
