# Удаление узла видеоконтроля ESP с этого компьютера.
param([string]$InstallDir = "C:\ESP-Camera", [switch]$Yes)

$ErrorActionPreference = "Continue"
$ToolsDir = Join-Path $InstallDir "tools"
$prefix = (Join-Path $InstallDir "python") + "\"

Write-Host "Удаление узла ESP Камера" -ForegroundColor Cyan
if (-not $Yes) {
    $answer = Read-Host "Удалить узел с этого компьютера? (да/нет)"
    if ($answer -notmatch '^(да|д|y|yes)$') { Write-Host "Отменено."; exit 0 }
}

Write-Host "Останавливаю узел..."
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
} | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }

Write-Host "Убираю автозапуск и ярлыки..."
Unregister-ScheduledTask -TaskName "ESP Camera Node" -Confirm:$false -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "ESP Camera Node.lnk") -Force -ErrorAction SilentlyContinue
Get-ChildItem ([Environment]::GetFolderPath("Desktop")) -Filter "ESP Камера - *.lnk" -ErrorAction SilentlyContinue | Remove-Item -Force

$py = Join-Path $InstallDir "python\python.exe"
$removeSecrets = $Yes
if (-not $Yes) { $removeSecrets = ((Read-Host "Удалить сохранённые пароли (камера, токен)? (да/нет)") -match '^(да|д|y|yes)$') }
if ($removeSecrets -and (Test-Path $py)) {
    $script = Join-Path $env:TEMP "esp_remove_secrets.py"
    $envFile = Join-Path $InstallDir "app\.env"
    @"
import keyring

def drop(service, user):
    try:
        keyring.delete_password(service, user)
    except Exception:
        pass

drop('esp-backend', 'api')
try:
    for line in open(r'$envFile', encoding='utf-8'):
        if line.startswith('CAMERA_USER='):
            drop('vigi-c440-rtsp', line.split('=', 1)[1].strip())
except OSError:
    pass
"@ | Set-Content -Path $script -Encoding UTF8
    & $py $script
    Remove-Item $script -Force -ErrorAction SilentlyContinue
    Write-Host "Пароли удалены."
}

$keepData = $true
if (-not $Yes) { $keepData = -not ((Read-Host "Удалить также журнал событий и снимки? (да/нет)") -match '^(да|д|y|yes)$') }
else { $keepData = $false }

if ($keepData) {
    foreach ($name in "python", "tools", "logs") { Remove-Item (Join-Path $InstallDir $name) -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item (Join-Path $InstallDir "VERSION") -Force -ErrorAction SilentlyContinue
    Get-ChildItem (Join-Path $InstallDir "app") -File -ErrorAction SilentlyContinue | Remove-Item -Force
    Write-Host "Программа удалена. Журнал событий и снимки оставлены в $InstallDir\app\captures"
} else {
    # Папка, из которой запущен этот скрипт, занята - дочищаем её отдельной командой после выхода.
    Start-Process cmd.exe -ArgumentList "/c timeout /t 3 /nobreak >nul & rmdir /s /q `"$InstallDir`"" -WindowStyle Hidden
    Write-Host "Папка $InstallDir будет удалена через несколько секунд."
}
Read-Host "Готово. Нажмите Enter"
