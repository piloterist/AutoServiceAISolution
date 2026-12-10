# Сборка установочного архива узла видеоконтроля (запускается на компьютере разработчика).
#
#   powershell -ExecutionPolicy Bypass -File Camera\installer\build-installer.ps1
#   powershell -ExecutionPolicy Bypass -File Camera\installer\build-installer.ps1 -BackendUrl https://esp.example.ru
#
# Результат: Camera\installer\dist\ESP-Camera-Setup-<версия>.zip - его и переносят на компьютер
# площадки. В архив не попадают пароли, токены, .env и журналы. Адрес сервера (если задан)
# подставляется в окно установки как значение по умолчанию.

param(
    [string]$BackendUrl = "",
    [string]$ApiToken = "",
    # Взять адрес сервера (NEXT_PUBLIC_API_URL) и токен (BACKEND_API_TOKEN) из корневого .env репозитория
    # и вшить в архив: оператор на площадке тогда вводит только данные камеры.
    [switch]$FromEnv,
    # Вшить в архив известные значения камеры: IP/логин/путь/код из bays.toml, пароль - из
    # Диспетчера учётных данных этого компьютера, MAC - для автопоиска камеры в чужой сети.
    [switch]$FromKeyring,
    [string]$CameraMac = "9C:A2:F4:DA:22:EA",
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Camera = Split-Path $Here -Parent
$Dist = Join-Path $Here "dist"
$Stage = Join-Path $Dist "ESP-Camera-Setup"
$VenvPython = Join-Path $Camera ".venv\Scripts\python.exe"

if (-not $Version) {
    $hash = ""
    try { $hash = (git -C $Camera rev-parse --short HEAD 2>$null) } catch {}
    $Version = (Get-Date -Format "yyyy.MM.dd-HHmm") + $(if ($hash) { "+$hash" } else { "" })
}

Write-Host "Сборка установщика, версия $Version" -ForegroundColor Cyan
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "app"), (Join-Path $Stage "tools") | Out-Null

# Файлы узла: только то, что нужно в работе и для диагностики на площадке.
$appFiles = @(
    "site_node.py", "watcher.py", "plate_pipeline.py", "plates.py", "bay_tracker.py", "bay_events.py", "vehicle_presence.py", "gate_tracker.py",
    "read_log.py", "stream_check.py", "pc_check.py", "selftest.py", "node_runner.py", "camera_locator.py",
    "save_password.py", "save_backend_token.py", "rtsp_probe.py", "resource_monitor.py", "requirements.txt", "bays.toml"
)
foreach ($name in $appFiles) {
    $src = Join-Path $Camera $name
    if (-not (Test-Path $src)) { throw "Нет файла $src" }
    Copy-Item $src (Join-Path $Stage "app\$name")
}

foreach ($name in "install.ps1", "uninstall.ps1", "Install.bat", "Uninstall.bat", "README.txt") {
    Copy-Item (Join-Path $Here $name) (Join-Path $Stage $name)
}
Copy-Item (Join-Path $Here "tools\*") (Join-Path $Stage "tools") -Recurse

# Точные версии библиотек - те, что проверены на этом компьютере.
if (-not (Test-Path $VenvPython)) { throw "Нет $VenvPython - нужно рабочее окружение Camera\.venv" }
$freeze = & $VenvPython -m pip freeze
if ($LASTEXITCODE -ne 0 -or -not $freeze) { throw "pip freeze не отработал" }
[IO.File]::WriteAllText((Join-Path $Stage "requirements.lock.txt"), (($freeze -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false))

[IO.File]::WriteAllText((Join-Path $Stage "VERSION"), "$Version`n", (New-Object Text.UTF8Encoding $false))
if ($FromEnv) {
    $envFile = Join-Path (Split-Path $Camera -Parent) ".env"
    if (-not (Test-Path $envFile)) { throw "Нет файла $envFile" }
    foreach ($line in Get-Content $envFile -Encoding UTF8) {
        if (-not $BackendUrl -and $line -match '^NEXT_PUBLIC_API_URL=(.+)$') { $BackendUrl = $Matches[1].Trim() }
        if (-not $ApiToken -and $line -match '^BACKEND_API_TOKEN=(.+)$') { $ApiToken = $Matches[1].Trim() }
    }
    if (-not $BackendUrl -or -not $ApiToken) { throw "В .env нет NEXT_PUBLIC_API_URL и/или BACKEND_API_TOKEN" }
}
$defaultsData = [ordered]@{ backend_url = $BackendUrl; api_token = $ApiToken }
if ($FromKeyring) {
    $toml = Get-Content (Join-Path $Camera "bays.toml") -Raw -Encoding UTF8
    function Get-First([string]$key) {
        $m = [regex]::Match($toml, '(?m)^' + $key + '\s*=\s*"([^"]*)"')
        if ($m.Success) { return $m.Groups[1].Value }
        return ""
    }
    $camUser = Get-First "user"
    $camPass = (& $VenvPython -c "import keyring; print(keyring.get_password('vigi-c440-rtsp', '$camUser') or '', end='')")
    if ($LASTEXITCODE -ne 0 -or -not $camPass) { throw "В Диспетчере учётных данных нет пароля камеры для '$camUser' (vigi-c440-rtsp)" }
    $defaultsData["camera_ip"] = Get-First "ip"
    $defaultsData["camera_user"] = $camUser
    $defaultsData["stream_path"] = Get-First "stream_path"
    $defaultsData["camera_code"] = Get-First "id"
    $defaultsData["camera_mac"] = $CameraMac
    $defaultsData["camera_password"] = $camPass
}
$defaults = $defaultsData | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $Stage "defaults.json"), $defaults, (New-Object Text.UTF8Encoding $false))

# Windows PowerShell 5.1 читает .ps1 без BOM как ANSI и ломает кириллицу, поэтому BOM обязателен.
# README открывается блокнотом - ему BOM тоже нужен.
$utf8Bom = New-Object Text.UTF8Encoding $true
Get-ChildItem $Stage -Recurse -File | Where-Object { $_.Extension -in ".ps1", ".txt" -and $_.Name -ne "requirements.lock.txt" } | ForEach-Object {
    $text = [IO.File]::ReadAllText($_.FullName, [Text.Encoding]::UTF8)
    [IO.File]::WriteAllText($_.FullName, $text, $utf8Bom)
}

# Контроль: код компилируется, скрипты PowerShell разбираются без ошибок.
foreach ($name in $appFiles | Where-Object { $_ -like "*.py" }) {
    & $VenvPython -m py_compile (Join-Path $Stage "app\$name")
    if ($LASTEXITCODE -ne 0) { throw "Ошибка компиляции $name" }
}
Get-ChildItem $Stage -Recurse -Filter *.ps1 | ForEach-Object {
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$null, [ref]$errors)
    if ($errors) { throw "Ошибка разбора $($_.Name): $($errors[0].Message)" }
}
Get-ChildItem (Join-Path $Stage "app") -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

$zip = Join-Path $Dist "ESP-Camera-Setup-$Version.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
# Записи пишем сами: .NET Framework кладёт в архив пути с обратным слэшем, а по формату нужен прямой.
$archive = [IO.Compression.ZipFile]::Open($zip, [IO.Compression.ZipArchiveMode]::Create)
try {
    $root = (Resolve-Path $Stage).Path.TrimEnd("\")
    foreach ($file in Get-ChildItem $Stage -Recurse -File) {
        $entryName = "ESP-Camera-Setup/" + $file.FullName.Substring($root.Length + 1).Replace("\", "/")
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, $entryName, [IO.Compression.CompressionLevel]::Optimal)
    }
} finally { $archive.Dispose() }

$size = [math]::Round((Get-Item $zip).Length / 1KB)
Write-Host "Готово: $zip ($size КБ)" -ForegroundColor Green
if ($ApiToken -or $FromKeyring) {
    Write-Host "ВНИМАНИЕ: в архив вшиты секреты (токен сервера и/или пароль камеры, defaults.json). Храните архив как секрет и удалите его после установки." -ForegroundColor Yellow
}
Write-Host "Папка для проверки без распаковки: $Stage"
