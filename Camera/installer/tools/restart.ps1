# Перезапуск узла видеоконтроля.
$ErrorActionPreference = "Continue"
$Root = Split-Path $PSScriptRoot -Parent
$App = Join-Path $Root "app"
$Logs = Join-Path $Root "logs"
$prefix = (Join-Path $Root "python") + "\"

Write-Host "Останавливаю узел..." -ForegroundColor Cyan
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
} | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
Start-Sleep -Seconds 2

Write-Host "Запускаю..." -ForegroundColor Cyan
$since = Get-Date
Start-Process -FilePath (Join-Path $Root "python\pythonw.exe") -ArgumentList ('"{0}"' -f (Join-Path $App "node_runner.py")) `
    -WorkingDirectory $App -WindowStyle Hidden

$ok = $false
for ($i = 0; $i -lt 45; $i++) {
    Start-Sleep -Seconds 2
    $log = Join-Path $Logs "node.log"
    if (Test-Path $log) {
        $fresh = Get-Content $log -Tail 60 -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object {
            $_.Length -gt 19 -and $_ -match "узел запущен, бэкенд" -and
            [datetime]::ParseExact($_.Substring(0, 19), "yyyy-MM-dd HH:mm:ss", $null) -ge $since.AddSeconds(-2)
        }
        if ($fresh) { $ok = $true; break }
    }
}
if ($ok) { Write-Host "Готово: узел запущен." -ForegroundColor Green }
else { Write-Host "Узел не подтвердил запуск за 90 секунд. Откройте ярлык «ESP Камера - Состояние»." -ForegroundColor Yellow }
Start-Sleep -Seconds 3
