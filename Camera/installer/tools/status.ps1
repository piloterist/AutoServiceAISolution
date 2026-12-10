# Состояние узла видеоконтроля: работает ли, давно ли он «дышит», видны ли камера и сервер.
$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$Root = Split-Path $PSScriptRoot -Parent
$Py = Join-Path $Root "python\python.exe"
$App = Join-Path $Root "app"
$Logs = Join-Path $Root "logs"

function Line([string]$Mark, [string]$Text, [string]$Color) { Write-Host ("  {0}  {1}" -f $Mark, $Text) -ForegroundColor $Color }

Write-Host ""
Write-Host "=== ESP Камера: состояние узла ===" -ForegroundColor Cyan
if (Test-Path (Join-Path $Root "VERSION")) { Write-Host ("Версия: " + (Get-Content (Join-Path $Root "VERSION") -Raw).Trim()) -ForegroundColor Gray }
Write-Host ""

# 1. Жив ли надзиратель: по файлу heartbeat.json (обновляется раз в 30 секунд)
$hbPath = Join-Path $Logs "heartbeat.json"
$running = $false
if (Test-Path $hbPath) {
    try {
        $hb = Get-Content $hbPath -Raw | ConvertFrom-Json
        $age = [int]((Get-Date) - [datetime]$hb.time).TotalSeconds
        $alive = $null -ne (Get-Process -Id $hb.runner_pid -ErrorAction SilentlyContinue)
        if ($alive -and $age -lt 120) {
            $running = $true
            Line "РАБОТАЕТ" ("узел запущен {0}, перезапусков: {1}, последний сигнал {2} с назад" -f $hb.runner_started_at, $hb.restarts, $age) Green
        } else {
            Line "НЕ РАБОТАЕТ" ("последний сигнал {0} с назад - узел остановлен или завис" -f $age) Red
        }
    } catch { Line "НЕ РАБОТАЕТ" "не удалось прочитать heartbeat.json" Red }
} else {
    Line "НЕ РАБОТАЕТ" "узел ещё ни разу не запускался" Red
}

# 2. Автозапуск
$task = Get-ScheduledTask -TaskName "ESP Camera Node" -ErrorAction SilentlyContinue
$startupLink = Join-Path ([Environment]::GetFolderPath("Startup")) "ESP Camera Node.lnk"
if ($task) { Line "OK" "автозапуск: задание в Планировщике («ESP Camera Node»), состояние $($task.State)" Green }
elseif (Test-Path $startupLink) { Line "OK" "автозапуск: ярлык в папке «Автозагрузка»" Green }
else { Line "!" "автозапуск не настроен: после перезагрузки узел сам не запустится" Yellow }

# 3. Связь (камера, сервер, токен) - быстрая проверка
Write-Host ""
Write-Host "Проверка связи..." -ForegroundColor Gray
if (Test-Path $Py) {
    Push-Location $App
    $out = & $Py "selftest.py" "--quick" 2>&1
    Pop-Location
    foreach ($line in $out) {
        if ("$line" -match '^(OK|WARN|FAIL)\|([^|]*)\|(.*)$') {
            $text = if ($Matches[3]) { "{0} ({1})" -f $Matches[2], $Matches[3] } else { $Matches[2] }
            switch ($Matches[1]) {
                "OK" { Line "OK" $text Green }
                "WARN" { Line "!" $text Yellow }
                default { Line "ОШИБКА" $text Red }
            }
        }
    }
}

# 4. Последние строки журнала
Write-Host ""
Write-Host "Последние строки журнала (logs\node.log):" -ForegroundColor Gray
$log = Join-Path $Logs "node.log"
if (Test-Path $log) { Get-Content $log -Tail 12 -Encoding UTF8 | ForEach-Object { Write-Host ("  " + $_) -ForegroundColor DarkGray } }
else { Write-Host "  журнала пока нет" -ForegroundColor DarkGray }

Write-Host ""
if (-not $running) { Write-Host "Узел не работает: нажмите ярлык «ESP Камера - Перезапустить»." -ForegroundColor Yellow }
Read-Host "Нажмите Enter, чтобы закрыть окно"
