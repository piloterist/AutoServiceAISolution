# Сбор диагностики узла видеоконтроля в один zip-файл для разработчика.
#
#   ярлык «ESP Камера - Журнал для разработчика»   или   collect-diagnostics.ps1
#
# Что внутри: сведения о компьютере и сети, состояние узла, настройки (без паролей), журналы
# установки и работы, результат свежей самопроверки, последние события, последний кадр камеры.
# Пароль камеры и токен сервера из текстов вычищаются (заменяются на ***).
# Ключ -NoImage - не класть кадр камеры; -Quiet - без окон и вопросов (для установщика).

param(
    [string]$InstallDir = "C:\ESP-Camera",
    [string]$OutDir = [Environment]::GetFolderPath("Desktop"),
    [switch]$NoImage,
    [switch]$Quiet
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Work = Join-Path $env:TEMP "esp-diag-$stamp"
$Py = Join-Path $InstallDir "python\python.exe"
$App = Join-Path $InstallDir "app"
$Logs = Join-Path $InstallDir "logs"
New-Item -ItemType Directory -Force -Path $Work | Out-Null

function Say([string]$text) { if (-not $Quiet) { Write-Host $text -ForegroundColor Gray } }
function Save([string]$name, $content) {
    $path = Join-Path $Work $name
    New-Item -ItemType Directory -Force -Path (Split-Path $path -Parent) | Out-Null
    [IO.File]::WriteAllText($path, (($content | Out-String)), (New-Object Text.UTF8Encoding $false))
}
function Tail-File([string]$path, [int]$maxBytes) {
    if (-not (Test-Path $path)) { return "" }
    $fs = [IO.File]::Open($path, "Open", "Read", "ReadWrite")
    try {
        $start = [math]::Max(0, $fs.Length - $maxBytes)
        [void]$fs.Seek($start, "Begin")
        $buf = New-Object byte[] ($fs.Length - $start)
        [void]$fs.Read($buf, 0, $buf.Length)
        return [Text.Encoding]::UTF8.GetString($buf)
    } finally { $fs.Dispose() }
}
function Copy-Tail([string]$source, [string]$destName, [int]$maxBytes) {
    if (Test-Path $source) { Save $destName (Tail-File $source $maxBytes) }
}
function Run-Py([string[]]$arguments, [int]$timeoutSec = 60) {
    if (-not (Test-Path $Py)) { return "(Python не установлен: $Py)" }
    $out = Join-Path $env:TEMP "esp-diag-out-$([guid]::NewGuid().ToString('N')).txt"
    try {
        $p = Start-Process -FilePath $Py -ArgumentList ($arguments | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) `
            -WorkingDirectory $App -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError "$out.err"
        $null = $p.Handle
        if (-not $p.WaitForExit($timeoutSec * 1000)) { try { $p.Kill() } catch {}; return "(прервано по таймауту $timeoutSec с)" }
        $text = ""
        if (Test-Path $out) { $text += Get-Content $out -Raw -Encoding UTF8 }
        if ((Test-Path "$out.err") -and (Get-Item "$out.err").Length -gt 0) { $text += "`n[stderr]`n" + (Get-Content "$out.err" -Raw -Encoding UTF8) }
        return $text
    } finally { Remove-Item $out, "$out.err" -Force -ErrorAction SilentlyContinue }
}

Say "Собираю сведения о компьютере..."
# ------------------------------------------------------------ компьютер ----
$sys = New-Object System.Collections.Generic.List[string]
try {
    $os = Get-CimInstance Win32_OperatingSystem
    $cs = Get-CimInstance Win32_ComputerSystem
    $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
    $sys.Add("Время сбора:      " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"))
    $sys.Add("Компьютер:        " + $env:COMPUTERNAME + "   пользователь: " + $env:USERNAME)
    $sys.Add("Windows:          " + $os.Caption + " " + $os.Version + " (сборка " + $os.BuildNumber + "), включён " + $os.LastBootUpTime)
    $sys.Add("Процессор:        " + $cpu.Name.Trim() + ", ядер " + $cpu.NumberOfCores + ", потоков " + $cpu.NumberOfLogicalProcessors)
    try {
        Add-Type -Namespace ESP -Name CpuDiag -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern bool IsProcessorFeaturePresent(uint feature);' -ErrorAction Stop
        $sys.Add("Инструкции:       AVX=" + [ESP.CpuDiag]::IsProcessorFeaturePresent(39) + "  AVX2=" + [ESP.CpuDiag]::IsProcessorFeaturePresent(40) + "  AVX512=" + [ESP.CpuDiag]::IsProcessorFeaturePresent(41))
    } catch {}
    $sys.Add("Память:           всего " + [math]::Round($cs.TotalPhysicalMemory / 1GB, 1) + " ГБ, свободно " + [math]::Round($os.FreePhysicalMemory / 1MB, 1) + " ГБ")
    $disk = Get-PSDrive -Name ($InstallDir.Substring(0, 1)) -ErrorAction SilentlyContinue
    if ($disk) { $sys.Add("Диск " + $InstallDir.Substring(0, 1) + ":          свободно " + [math]::Round($disk.Free / 1GB, 1) + " ГБ") }
    $sys.Add("Часовой пояс:     " + (Get-TimeZone).Id + " (UTC" + (Get-TimeZone).BaseUtcOffset + ")")
    # Get-ExecutionPolicy на части систем не загружается - не даём ему оборвать остальной раздел.
    $policy = try { [string](Get-ExecutionPolicy) } catch { "не определена" }
    $sys.Add("PowerShell:       " + $PSVersionTable.PSVersion + ", политика " + $policy)
    $sys.Add("Видеокарта:       " + ((Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }) -join "; "))
    $sys.Add("Антивирус:        " + ((Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | ForEach-Object { $_.displayName }) -join "; "))
} catch { $sys.Add("Ошибка сбора: " + $_.Exception.Message) }
Save "01-computer.txt" ($sys -join "`n")

# ------------------------------------------------------------------ сеть ----
Say "Проверяю сеть..."
$net = New-Object System.Collections.Generic.List[string]
try {
    foreach ($a in (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' })) {
        $net.Add("адрес: " + $a.IPAddress + "/" + $a.PrefixLength + "  (" + $a.InterfaceAlias + ")")
    }
    foreach ($r in (Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue)) { $net.Add("шлюз: " + $r.NextHop + "  (интерфейс " + $r.InterfaceAlias + ")") }
    $net.Add("прокси WinHTTP: " + ((& netsh.exe winhttp show proxy 2>&1) -join " "))
    try { $net.Add("прокси пользователя: " + (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings").ProxyServer) } catch {}
} catch { $net.Add("Ошибка: " + $_.Exception.Message) }

$backend = ""; $cameraIp = ""; $cameraPort = 554
$envFile = Join-Path $App ".env"
if (Test-Path $envFile) {
    foreach ($line in (Get-Content $envFile -Encoding UTF8)) {
        if ($line -match '^ESP_BACKEND_URL=(.+)$') { $backend = $Matches[1].Trim() }
        if ($line -match '^CAMERA_IP=(.+)$') { $cameraIp = $Matches[1].Trim() }
    }
}
foreach ($url in "https://www.python.org/", "https://pypi.org/simple/pip/", $(if ($backend) { $backend.TrimEnd("/") + "/health" })) {
    if (-not $url) { continue }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try { $code = (Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 20).StatusCode }
    catch { $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { "ошибка: " + $_.Exception.Message } }
    $net.Add("GET $url -> $code, $($sw.ElapsedMilliseconds) мс")
}
if ($cameraIp) {
    try {
        $client = New-Object Net.Sockets.TcpClient
        $task = $client.ConnectAsync($cameraIp, $cameraPort)
        # Отказ в соединении приходит исключением, а не значением - считаем его «нет соединения».
        $okc = try { $task.Wait(4000) -and $client.Connected } catch { $false }
        $client.Close()
        $net.Add("камера ${cameraIp}:$cameraPort -> " + $(if ($okc) { "порт открыт" } else { "НЕТ СОЕДИНЕНИЯ" }))
    } catch { $net.Add("камера ${cameraIp}:$cameraPort -> ошибка: " + $_.Exception.Message) }
    $arpLine = (& arp.exe -a $cameraIp 2>$null) | Where-Object { $_ -match $cameraIp } | Select-Object -First 1
    if ($arpLine) { $net.Add("ARP: " + $arpLine.Trim()) }
}
if ($cameraIp) {
    # Качество канала до камеры: потери и задержка (для ПК на Wi-Fi это главный показатель надёжности).
    try {
        $replies = @(Test-Connection -ComputerName $cameraIp -Count 10 -ErrorAction SilentlyContinue)
        if ($replies.Count -gt 0) {
            $times = @($replies | ForEach-Object { $_.ResponseTime })
            $net.Add(("ping камеры: ответов {0} из 10, задержка среднее {1:N0} мс, максимум {2} мс" -f $replies.Count, ($times | Measure-Object -Average).Average, ($times | Measure-Object -Maximum).Maximum))
        } else { $net.Add("ping камеры: ответов 0 из 10 (камера может не отвечать на ping, это не всегда ошибка)") }
    } catch { $net.Add("ping камеры: ошибка " + $_.Exception.Message) }
}
try {
    $net.Add("")
    $net.Add("Физические сетевые адаптеры:")
    foreach ($ad in (Get-NetAdapter -Physical -ErrorAction SilentlyContinue)) {
        $net.Add(("  {0}: {1}, {2}, {3}" -f $ad.Name, $ad.Status, $ad.LinkSpeed, $ad.InterfaceDescription))
    }
    $wlan = (& netsh.exe wlan show interfaces 2>&1) -join "`n"
    if ($wlan -match 'SSID') { $net.Add(""); $net.Add("Wi-Fi (netsh wlan show interfaces):"); $net.Add($wlan) }
} catch {}
Save "02-network.txt" ($net -join "`n")

# ------------------------------------------------------------- установка ----
Say "Собираю состояние установки..."
$state = New-Object System.Collections.Generic.List[string]
$state.Add("Папка установки: $InstallDir (существует: $(Test-Path $InstallDir))")
foreach ($f in "VERSION") { if (Test-Path (Join-Path $InstallDir $f)) { $state.Add("Версия установки: " + (Get-Content (Join-Path $InstallDir $f) -Raw).Trim()) } }
if (Test-Path $InstallDir) {
    $state.Add("`nФайлы (до глубины 2):")
    Get-ChildItem $InstallDir -Recurse -Depth 1 -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch '\\python\\' } |
        ForEach-Object { $state.Add(("  {0}  {1,10}  {2}" -f $_.LastWriteTime.ToString("yyyy-MM-dd HH:mm"), $(if ($_.PSIsContainer) { "<dir>" } else { $_.Length }), $_.FullName.Substring($InstallDir.Length))) }
}
$state.Add("`nPython: " + (Run-Py @("-V") 20).Trim())
$task = Get-ScheduledTask -TaskName "ESP Camera Node" -ErrorAction SilentlyContinue
if ($task) {
    $info = Get-ScheduledTaskInfo -TaskName "ESP Camera Node" -ErrorAction SilentlyContinue
    $state.Add("Планировщик: задание есть, состояние " + $task.State + ", последний запуск " + $info.LastRunTime + ", результат " + $info.LastTaskResult)
} else { $state.Add("Планировщик: задания «ESP Camera Node» нет") }
$state.Add("Ярлык в Автозагрузке: " + (Test-Path (Join-Path ([Environment]::GetFolderPath("Startup")) "ESP Camera Node.lnk")))
$state.Add("Ярлыки на рабочем столе: " + ((Get-ChildItem ([Environment]::GetFolderPath("Desktop")) -Filter "ESP Камера*.lnk" -ErrorAction SilentlyContinue | ForEach-Object { $_.Name }) -join "; "))
$prefix = (Join-Path $InstallDir "python") + "\"
$procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) }
if ($procs) {
    foreach ($p in $procs) {
        $gp = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
        $state.Add(("Процесс {0} pid {1}: запущен {2}, ЦП {3:N0} с, память {4:N0} МБ" -f $p.Name, $p.ProcessId, $(if ($gp) { $gp.StartTime } else { "?" }), $(if ($gp) { $gp.CPU } else { 0 }), $(if ($gp) { $gp.WorkingSet64 / 1MB } else { 0 })))
    }
} else { $state.Add("Процессы узла: НЕ ЗАПУЩЕНЫ") }
$hb = Join-Path $Logs "heartbeat.json"
if (Test-Path $hb) { $state.Add("heartbeat.json: " + (Get-Content $hb -Raw)) } else { $state.Add("heartbeat.json: нет") }
$state.Add("`nНаличие записей в Диспетчере учётных данных (значения не выводятся):")
$state.Add((Run-Py @("-c", "import keyring, os; e = dict(l.strip().split('=', 1) for l in open('.env', encoding='utf-8') if '=' in l); u = e.get('CAMERA_USER', 'admin'); print('  пароль камеры:', bool(keyring.get_password('vigi-c440-rtsp', u)), '| токен сервера:', bool(keyring.get_password('esp-backend', 'api')))") 20).Trim())
Save "03-install-state.txt" ($state -join "`n")

Save "04-pip-freeze.txt" (Run-Py @("-m", "pip", "freeze") 60)
if (Test-Path (Join-Path $App "bays.toml")) { Save "05-bays.toml" (Get-Content (Join-Path $App "bays.toml") -Raw -Encoding UTF8) }
if (Test-Path $envFile) { Save "05-app.env" (Get-Content $envFile -Raw -Encoding UTF8) }

# --------------------------------------------------------------- журналы ----
Say "Копирую журналы..."
Copy-Tail (Join-Path $Logs "node.log") "logs/node.log" 2MB
Copy-Tail (Join-Path $Logs "node.log.1") "logs/node.log.1" 1MB
if (Test-Path $Logs) {
    foreach ($f in Get-ChildItem $Logs -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike "node.log*" -and $_.Name -ne "heartbeat.json" }) {
        Copy-Tail $f.FullName ("logs/" + $f.Name) 300KB
    }
}
$readsDir = Join-Path $App "captures\reads"
if (Test-Path $readsDir) {
    $latest = Get-ChildItem $readsDir -Filter *.jsonl -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 2
    foreach ($f in $latest) { Copy-Tail $f.FullName ("reads/" + $f.Name) 300KB }
}

# --------------------------------------------------------------- события ----
$eventsScript = @"
import sqlite3, sys
path = r'$App\captures\events.sqlite'
try:
    con = sqlite3.connect('file:' + path + '?mode=ro', uri=True)
except Exception as exc:
    print('база событий недоступна:', exc); sys.exit(0)
print('события по типам за 7 дней:')
for row in con.execute("select event_type, count(*), max(ts) from events where ts > datetime('now','-7 day') group by 1"):
    print('  ', row)
print('последние 40 событий (время, бокс, тип, номер, уверенность, направление, статус, синхронизация):')
for row in con.execute("select ts, bay_id, event_type, plate_normalized, ocr_confidence, direction, review_status, synced_at from events order by ts desc limit 40"):
    print('  ', row)
print('интервалы занятости (последние 15):')
for row in con.execute("select bay_id, plate_normalized, started_at, ended_at from occupancy order by started_at desc limit 15"):
    print('  ', row)
"@
$eventsFile = Join-Path $env:TEMP "esp-diag-events.py"
[IO.File]::WriteAllText($eventsFile, $eventsScript, (New-Object Text.UTF8Encoding $false))
Save "06-events.txt" (Run-Py @($eventsFile) 30)
Remove-Item $eventsFile -Force -ErrorAction SilentlyContinue

# ----------------------------------------------------------- самопроверка ----
Say "Запускаю самопроверку (до минуты)..."
$selftest = Run-Py @("selftest.py") 120
Save "07-selftest-now.txt" $selftest

# ----------------------------------------------------------- кадр камеры ----
$image = Join-Path $App "captures\install_test.jpg"
if (-not $NoImage -and (Test-Path $image)) { Copy-Item $image (Join-Path $Work "camera-frame.jpg") -Force }

# --------------------------------------------------- вычистка секретов ----
Say "Убираю секреты из текстов..."
$secrets = @()
if (Test-Path $Py) {
    $raw = Run-Py @("-c", "import keyring; e = dict(l.strip().split('=', 1) for l in open('.env', encoding='utf-8') if '=' in l); print(keyring.get_password('vigi-c440-rtsp', e.get('CAMERA_USER', 'admin')) or ''); print(keyring.get_password('esp-backend', 'api') or '')") 20
    $secrets = @($raw -split "`r?`n" | Where-Object { $_.Length -ge 4 -and $_ -notmatch '^\(' })
}
function Redact-Work {
  foreach ($file in Get-ChildItem $Work -Recurse -File | Where-Object { $_.Extension -ne ".jpg" }) {
    $text = [IO.File]::ReadAllText($file.FullName, [Text.Encoding]::UTF8)
    foreach ($s in $secrets) { $text = $text.Replace($s, "***") }
    $text = [regex]::Replace($text, '(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}', '${1}***')
    $text = [regex]::Replace($text, 'rtsp://([^:@/\s]+):[^@\s]+@', 'rtsp://${1}:***@')
    $text = [regex]::Replace($text, '(?i)((?:password|passwd|api_token|token|secret)\s*[=:]\s*)\S+', '${1}***')
    [IO.File]::WriteAllText($file.FullName, $text, (New-Object Text.UTF8Encoding $false))
  }
}
Redact-Work

# --------------------------------------------------------------- резюме ----
$summary = New-Object System.Collections.Generic.List[string]
$summary.Add("ДИАГНОСТИКА УЗЛА ESP КАМЕРА  ($stamp)")
if (Test-Path (Join-Path $InstallDir "VERSION")) { $summary.Add("Версия: " + (Get-Content (Join-Path $InstallDir "VERSION") -Raw).Trim()) }
$summary.Add("")
$problems = New-Object System.Collections.Generic.List[string]
if (-not (Test-Path $Py)) { $problems.Add("Python не установлен: установка не дошла до этого шага") }
if (-not $procs) { $problems.Add("Узел не запущен (нет процессов в $InstallDir\python)") }
if ($hb -and (Test-Path $hb)) {
    try {
        $h = Get-Content $hb -Raw | ConvertFrom-Json
        $age = [int]((Get-Date) - [datetime]$h.time).TotalSeconds
        if ($age -gt 120) { $problems.Add("Последний сигнал узла $age с назад (остановлен или завис)") }
        if ($h.restarts -gt 3) { $problems.Add("Узел перезапускался $($h.restarts) раз") }
    } catch {}
}
foreach ($line in ($selftest -split "`r?`n")) { if ($line -match '^FAIL\|([^|]*)\|(.*)$') { $problems.Add("Самопроверка: " + $Matches[1] + " (" + $Matches[2] + ")") } }
$nodeTail = Tail-File (Join-Path $Logs "node.log") 200KB
if ($nodeTail -match 'Traceback') { $problems.Add("В журнале узла есть Traceback (ошибки Python)") }
$streamFails = ([regex]::Matches($nodeTail, 'поток не открылся')).Count
if ($streamFails -gt 0) { $problems.Add("Поток камеры не открывался $streamFails раз(а) в последних записях журнала") }
if ($nodeTail -match '401|403') { $problems.Add("Сервер отвечает 401/403: токен не принят") }
if (Test-Path (Join-Path $Logs "install-*.log")) {}
$summary.Add("Найденные проблемы:")
if ($problems.Count -eq 0) { $summary.Add("  не обнаружено") } else { foreach ($p in $problems) { $summary.Add("  - " + $p) } }
$summary.Add("")
$summary.Add("Самопроверка:")
foreach ($line in ($selftest -split "`r?`n" | Where-Object { $_ -match '^(OK|WARN|FAIL)\|' })) { $summary.Add("  " + $line) }
$summary.Add("")
$summary.Add("Последние строки журнала узла:")
foreach ($line in (($nodeTail -split "`r?`n" | Where-Object { $_ }) | Select-Object -Last 15)) { $summary.Add("  " + $line) }
$summary.Add("")
$summary.Add("Состав: 01-computer, 02-network, 03-install-state, 04-pip-freeze, 05-bays.toml/.env, 06-events, 07-selftest-now, logs/, reads/, camera-frame.jpg")
Save "00-SUMMARY.txt" ($summary -join "`n")
Redact-Work   # резюме собрано из сырых журналов - вычищаем и его

# ------------------------------------------------------------------- zip ----
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$zipPath = Join-Path $OutDir "ESP-diagnostics-$stamp.zip"
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::Open($zipPath, [IO.Compression.ZipArchiveMode]::Create)
try {
    $root = (Resolve-Path $Work).Path.TrimEnd("\")
    foreach ($file in Get-ChildItem $Work -Recurse -File) {
        $name = "ESP-diagnostics/" + $file.FullName.Substring($root.Length + 1).Replace("\", "/")
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, $name, [IO.Compression.CompressionLevel]::Optimal)
    }
} finally { $archive.Dispose() }
Remove-Item $Work -Recurse -Force -ErrorAction SilentlyContinue

$sizeKb = [math]::Round((Get-Item $zipPath).Length / 1KB)
if (-not $Quiet) {
    Write-Host ""
    Write-Host "Готово: $zipPath ($sizeKb КБ)" -ForegroundColor Green
    Write-Host "Пришлите этот файл разработчику." -ForegroundColor Green
    try { Start-Process explorer.exe -ArgumentList "/select,`"$zipPath`"" } catch {}
    Start-Sleep -Seconds 2
}
Write-Output $zipPath
