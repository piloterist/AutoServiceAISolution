# Установка узла видеоконтроля ESP на компьютер площадки.
#
# Запуск: двойной щелчок по Install.bat (он вызывает этот файл). Права администратора не нужны
# (Windows может один раз спросить подтверждение, только если не хватает системных библиотек).
#
# Что делает:
#   1. проверяет компьютер и интернет;
#   2. спрашивает: адрес камеры, её логин/пароль, адрес сервера ESP и токен;
#   3. кладёт узел в C:\ESP-Camera, скачивает переносной Python и нужные библиотеки;
#   4. сохраняет пароли в Диспетчер учётных данных Windows (в файлах паролей нет);
#   5. скачивает модели распознавания, проверяет камеру, кадр, связь с сервером и распознавание;
#   6. включает автозапуск при входе в Windows, запускает узел, создаёт ярлыки на рабочем столе.
#
# Повторный запуск = обновление: настройки, bays.toml, пароли и журнал событий сохраняются.
# Ключ -Reconfigure (ярлык «ESP Камера - Настройки») меняет только настройки и пароли.

param(
    [switch]$Reconfigure,
    [string]$InstallDir = "C:\ESP-Camera",
    [string]$ConfigFile,        # JSON для тихой установки; пароль и токен - из переменных окружения
    [switch]$SkipTask,
    [switch]$SkipShortcuts,
    [switch]$SkipPower,
    [switch]$SkipSelfTest
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
try { [Net.WebRequest]::DefaultWebProxy.Credentials = [Net.CredentialCache]::DefaultNetworkCredentials } catch {}

$PyVersion = "3.14.0"
$PyShort = "314"
$TaskName = "ESP Camera Node"
$KeyringCamera = "vigi-c440-rtsp"
$KeyringBackend = "esp-backend"
$Silent = [bool]$ConfigFile

$PackageDir = $PSScriptRoot
$LogDir = Join-Path $InstallDir "logs"
$AppDir = Join-Path $InstallDir "app"
$ToolsDir = Join-Path $InstallDir "tools"
$PyDir = Join-Path $InstallDir "python"
$Py = Join-Path $PyDir "python.exe"
$Pyw = Join-Path $PyDir "pythonw.exe"
$script:StepNo = 0
$script:Problems = @()

# ---------------------------------------------------------------- вывод ----

# Журнал шагов пишется сразу, строка за строкой: транскрипт PowerShell сбрасывается на диск только при
# остановке и в пакет диагностики попал бы пустым.
$script:StepLog = $null
function Log-Line([string]$Text) {
    if (-not $script:StepLog) { return }
    try { [IO.File]::AppendAllText($script:StepLog, ("{0:HH:mm:ss} {1}`r`n" -f (Get-Date), $Text), (New-Object Text.UTF8Encoding $false)) } catch {}
}
function Write-Step([string]$Title) {
    $script:StepNo++
    Write-Host ""
    Write-Host ("[{0}] {1}" -f $script:StepNo, $Title) -ForegroundColor Cyan
    Log-Line ("[{0}] {1}" -f $script:StepNo, $Title)
}
function Write-Ok([string]$Text) { Write-Host ("    OK   " + $Text) -ForegroundColor Green; Log-Line ("  OK   " + $Text) }
function Write-Info([string]$Text) { Write-Host ("         " + $Text) -ForegroundColor Gray; Log-Line ("       " + $Text) }
function Write-Warn([string]$Text) {
    Write-Host ("    !    " + $Text) -ForegroundColor Yellow
    $script:Problems += ("ВНИМАНИЕ: " + $Text)
    Log-Line ("  !    " + $Text)
}
function Write-Bad([string]$Text) {
    Write-Host ("    ОШИБКА  " + $Text) -ForegroundColor Red
    $script:Problems += ("ОШИБКА: " + $Text)
    Log-Line ("  ОШИБКА  " + $Text)
}

function Show-Message([string]$Text, [string]$Title = "ESP Камера", [string]$Icon = "Information") {
    if ($Silent) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show($Text, $Title, "OK", $Icon)
    } catch {}
}

# -------------------------------------------------------------- помощники ----

function Download-File([string]$Url, [string]$Dest) {
    for ($try = 1; $try -le 3; $try++) {
        try {
            Invoke-WebRequest -Uri $Url -OutFile $Dest -UseBasicParsing
            return
        } catch {
            if ($try -eq 3) { throw "Не удалось скачать $Url : $($_.Exception.Message)" }
            Start-Sleep -Seconds (3 * $try)
        }
    }
}

# Запуск внешней программы с выводом в файлы журнала; возвращает код выхода.
function Invoke-Native {
    param(
        [string]$File,
        [string[]]$Arguments,
        [string]$Tag,
        [string]$WorkDir = $InstallDir,
        [switch]$Dots
    )
    $out = Join-Path $LogDir "$Tag.out.txt"
    $err = Join-Path $LogDir "$Tag.err.txt"
    $argLine = ($Arguments | ForEach-Object {
        if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join " "
    $p = Start-Process -FilePath $File -ArgumentList $argLine -WorkingDirectory $WorkDir `
        -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    # Без обращения к Handle Windows PowerShell 5.1 после завершения отдаёт ExitCode = $null.
    $null = $p.Handle
    $ticks = 0
    while (-not $p.HasExited) {
        Start-Sleep -Milliseconds 500
        $ticks++
        if ($Dots -and ($ticks % 6 -eq 0)) { Write-Host -NoNewline "." }
    }
    if ($Dots) { Write-Host "" }
    $p.WaitForExit()
    if ($null -eq $p.ExitCode) { return 1 }
    return [int]$p.ExitCode
}

function Read-Log([string]$Tag) {
    $parts = @()
    foreach ($suffix in "out", "err") {
        $path = Join-Path $LogDir "$Tag.$suffix.txt"
        if (Test-Path $path) { $parts += (Get-Content $path -Raw -ErrorAction SilentlyContinue) }
    }
    return ($parts -join "`n")
}

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding $false))
}

function Test-HasSecret([string]$Service, [string]$User) {
    if (-not (Test-Path $Py)) { return $false }
    $code = "import keyring,sys; sys.exit(0 if keyring.get_password('$Service','$User') else 1)"
    return ((Invoke-Native $Py @("-c", $code) "secret-check") -eq 0)
}

# Собирает пакет диагностики (zip на рабочем столе) и возвращает его путь; при сбое - $null.
function Invoke-Diagnostics {
    try { Stop-Transcript | Out-Null } catch {}   # сбросить журнал на диск, чтобы он попал в пакет
    foreach ($dir in $ToolsDir, (Join-Path $PackageDir "tools")) {
        $script = Join-Path $dir "collect-diagnostics.ps1"
        if (-not (Test-Path $script)) { continue }
        try {
            $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script -InstallDir $InstallDir -Quiet 2>$null
            $zip = @($out | Where-Object { $_ -like "*ESP-diagnostics-*.zip" }) | Select-Object -Last 1
            if ($zip -and (Test-Path $zip)) { return [string]$zip }
        } catch {}
    }
    return $null
}

function Stop-Node {
    # Всё, что запущено из нашей папки python (надзиратель и узел), - иначе файлы заняты.
    $prefix = (Join-Path $InstallDir "python") + "\"
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
    } | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
    Start-Sleep -Seconds 1
}

function Start-Node {
    Start-Process -FilePath $Pyw -ArgumentList ('"{0}"' -f (Join-Path $AppDir "node_runner.py")) `
        -WorkingDirectory $AppDir -WindowStyle Hidden
}

# --------------------------------------------------------------- настройки ----

function Get-TomlValue([string]$Text, [string]$Key) {
    $m = [regex]::Match($Text, '(?m)^' + $Key + '\s*=\s*"([^"]*)"')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Set-TomlValue([string]$Text, [string]$Key, [string]$Value) {
    # Заменяем только первое вхождение (в шаблоне это блок [[camera]]).
    $regex = New-Object System.Text.RegularExpressions.Regex('(?m)^(' + $Key + '\s*=\s*)"[^"]*"')
    $evaluator = [System.Text.RegularExpressions.MatchEvaluator]{ param($m) $m.Groups[1].Value + '"' + $Value + '"' }
    return $regex.Replace($Text, $evaluator, 1)
}

function Get-ExistingSettings {
    $s = @{
        backend_url = ""; camera_ip = "192.168.31.209"; camera_user = "admin"
        stream_path = "/stream1"; camera_code = "cam1"
    }
    $defaults = Join-Path $PackageDir "defaults.json"
    if (Test-Path $defaults) {
        try {
            $d = Get-Content $defaults -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($d.backend_url) { $s.backend_url = [string]$d.backend_url }
            # Токен и адрес сервера могут быть вшиты при сборке архива (build-installer.ps1 -FromEnv).
            if ($d.api_token -and $d.backend_url) { $s.preset_token = [string]$d.api_token }
            # Известные значения камеры (build-installer.ps1 -FromKeyring): оператору их вводить не нужно.
            foreach ($key in "camera_ip", "camera_user", "stream_path", "camera_code", "camera_mac") {
                if ($d.$key) { $s[$key] = [string]$d.$key }
            }
            if ($d.camera_password) { $s.preset_camera_password = [string]$d.camera_password }
        } catch {}
    }
    $envFile = Join-Path $AppDir ".env"
    if (Test-Path $envFile) {
        foreach ($line in (Get-Content $envFile -Encoding UTF8)) {
            if ($line -match '^ESP_BACKEND_URL=(.*)$') { $s.backend_url = $Matches[1].Trim() }
            if ($line -match '^CAMERA_MAC=(.+)$') { $s.camera_mac = $Matches[1].Trim() }
        }
    }
    $toml = Join-Path $AppDir "bays.toml"
    if (Test-Path $toml) {
        $text = [IO.File]::ReadAllText($toml, [Text.Encoding]::UTF8)
        foreach ($pair in @(@("ip", "camera_ip"), @("user", "camera_user"), @("stream_path", "stream_path"), @("id", "camera_code"))) {
            $v = Get-TomlValue $text $pair[0]
            if ($v) { $s[$pair[1]] = $v }
        }
    }
    $s.has_camera_secret = Test-HasSecret $KeyringCamera $s.camera_user
    $s.has_token_secret = Test-HasSecret $KeyringBackend "api"
    return $s
}

# Адреса для поиска камеры. Сначала сети интерфейсов со шлюзом (по ним идёт интернет, то есть это
# настоящая сеть, а не Hyper-V/WSL/VPN), затем остальные. Обычная сеть /24 = 254 адреса; для масок
# от /22 до /23 (роутеры с большим диапазоном) просматривается вся сеть, но не больше 1022 адресов.
function Convert-IpToLong([string]$ip) {
    $b = [Net.IPAddress]::Parse($ip).GetAddressBytes()
    return ([long]$b[0] * 16777216) + ([long]$b[1] * 65536) + ([long]$b[2] * 256) + [long]$b[3]
}
function Convert-LongToIp([long]$n) {
    return ("{0}.{1}.{2}.{3}" -f [math]::Floor($n / 16777216), ([math]::Floor($n / 65536) % 256), ([math]::Floor($n / 256) % 256), ($n % 256))
}
function Get-ScanHosts {
    $entries = @()
    try {
        $configs = @(Get-NetIPConfiguration -ErrorAction Stop | Where-Object { $_.IPv4Address })
        $ordered = @($configs | Where-Object { $_.IPv4DefaultGateway }) + @($configs | Where-Object { -not $_.IPv4DefaultGateway })
        foreach ($c in $ordered) {
            foreach ($a in $c.IPv4Address) { $entries += [pscustomobject]@{ Ip = $a.IPAddress; Prefix = [int]$a.PrefixLength } }
        }
    } catch {
        foreach ($a in (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
            $entries += [pscustomobject]@{ Ip = $a.IPAddress; Prefix = [int]$a.PrefixLength }
        }
    }
    $hosts = New-Object System.Collections.Generic.List[string]
    $seen = @{}
    $subnets = 0
    foreach ($e in $entries) {
        if ($e.Ip -match '^(127\.|169\.254\.)' -or $subnets -ge 6) { continue }
        $ipLong = Convert-IpToLong $e.Ip
        $prefix = if ($e.Prefix -ge 22 -and $e.Prefix -le 24) { $e.Prefix } else { 24 }
        $size = [math]::Pow(2, 32 - $prefix)
        $network = $ipLong - ($ipLong % $size)
        if ($seen.ContainsKey([string]$network)) { continue }
        $seen[[string]$network] = $true
        $subnets++
        for ($n = $network + 1; $n -lt $network + $size - 1; $n++) {
            if ($n -ne $ipLong) { $hosts.Add((Convert-LongToIp $n)) }
        }
    }
    return $hosts.ToArray()
}

# Поиск камер в локальной сети: устройства с открытым портом RTSP (554). Камеру опознаём по MAC
# (из таблицы ARP, она заполняется самим сканированием). -Hosts нужен только тестам.
function Find-Cameras {
    param([string[]]$Hosts, [int]$Port = 554, [string]$KnownMac = "")
    if (-not $Hosts) { $Hosts = @(Get-ScanHosts) }
    $probes = foreach ($h in $Hosts) {
        $client = New-Object System.Net.Sockets.TcpClient
        [pscustomobject]@{ Ip = $h; Client = $client; Task = $client.ConnectAsync($h, $Port) }
    }
    try { [void][System.Threading.Tasks.Task]::WaitAll(@($probes | ForEach-Object { $_.Task }), 2500) } catch {}
    $open = @($probes | Where-Object { $_.Task.Status -eq "RanToCompletion" -and $_.Client.Connected })
    foreach ($p in $probes) { try { $p.Client.Close() } catch {} }

    $arp = @{}
    foreach ($line in (& arp.exe -a 2>$null)) {
        if ($line -match '^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(-[0-9a-fA-F]{2}){5})\s') {
            $arp[$Matches[1]] = $Matches[2].Replace("-", ":").ToUpper()
        }
    }
    $want = $KnownMac.ToUpper().Replace("-", ":")
    $result = @($open | ForEach-Object {
        $mac = $arp[$_.Ip]
        [pscustomobject]@{ Ip = $_.Ip; Mac = $mac; Known = [bool]($want -and $mac -eq $want) }
    })
    return @($result | Sort-Object @{ Expression = { -not $_.Known } }, Ip)
}

# Что делать с результатом поиска: вернуть IP, который можно подставлять сам, и текст-пояснение.
function Resolve-CameraSearch($found) {
    $found = @($found)
    $known = @($found | Where-Object { $_.Known })
    if ($known.Count -ge 1) { return @{ Ip = $known[0].Ip; Text = "Камера найдена по MAC-адресу: $($known[0].Ip)" } }
    if ($found.Count -eq 1) { return @{ Ip = $found[0].Ip; Text = "Найдено одно устройство с портом камеры: $($found[0].Ip)" } }
    if ($found.Count -gt 1) {
        $list = ($found | ForEach-Object { "$($_.Ip)  $($_.Mac)" }) -join "; "
        return @{ Ip = $null; Text = "Найдено несколько устройств с портом камеры, выберите свою: $list" }
    }
    return @{ Ip = $null; Text = "Камера в этой сети не найдена. Проверьте: камера включена (после включения ждать 1-2 минуты) и подключена к роутеру или коммутатору; компьютер подключён к основной Wi-Fi сети, а не к гостевой (в гостевой устройства не видят друг друга); в камере не задан постоянный IP из другой сети. IP камеры можно посмотреть в списке устройств роутера (камера называется IPC) и ввести вручную." }
}

function Test-Settings($s, [bool]$NeedSecrets) {
    if ($s.camera_ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return "IP камеры должен быть вида 192.168.31.209" }
    if ([string]::IsNullOrWhiteSpace($s.camera_user)) { return "Укажите логин камеры" }
    if ($s.stream_path -notmatch '^/') { return "Путь потока должен начинаться с /, например /stream1" }
    if ($s.camera_code -notmatch '^[A-Za-z0-9_-]+$') { return "Код камеры - латиница, цифры, - и _ (как на странице «Боксы»)" }
    if ($s.backend_url -notmatch '^https?://[^\s/]+') { return "Адрес сервера должен начинаться с http:// или https://" }
    if ($NeedSecrets -and [string]::IsNullOrEmpty($s.camera_password)) { return "Введите пароль камеры" }
    if ($NeedSecrets -and [string]::IsNullOrEmpty($s.api_token)) { return "Введите токен доступа к серверу" }
    return $null
}

function Show-SetupForm($d) {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()

    $form = New-Object System.Windows.Forms.Form
    $form.Text = if ($Reconfigure) { "ESP Камера - настройки узла" } else { "ESP Камера - установка узла" }
    $form.StartPosition = "CenterScreen"
    $form.FormBorderStyle = "FixedDialog"
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $form.ClientSize = New-Object System.Drawing.Size(500, 600)

    $keepNote = " (пусто - оставить прежний)"
    $defs = @(
        @{ k = "backend_url"; t = "Адрес сервера ESP"; v = $d.backend_url; secret = $false; h = "куда узел отправляет события, например https://esp.example.ru" },
        @{ k = "api_token"; t = "Токен доступа к серверу (API_TOKEN)"; v = ""; secret = $true; h = $(if ($d.has_token_secret) { "уже сохранён" + $keepNote } else { "выдаёт администратор ESP" }) },
        @{ k = "camera_ip"; t = "IP-адрес камеры"; v = $d.camera_ip; secret = $false; h = "в сети площадки, например 192.168.31.209" },
        @{ k = "camera_user"; t = "Логин камеры"; v = $d.camera_user; secret = $false; h = "обычно admin" },
        @{ k = "camera_password"; t = "Пароль камеры"; v = ""; secret = $true; h = $(if ($d.has_camera_secret) { "уже сохранён" + $keepNote } else { "пароль администратора камеры" }) },
        @{ k = "stream_path"; t = "Путь видеопотока"; v = $d.stream_path; secret = $false; h = "VIGI: /stream1 - основной поток" },
        @{ k = "camera_code"; t = "Код камеры на странице «Боксы»"; v = $d.camera_code; secret = $false; h = "поле «Камера» у бокса в ESP; обычно cam1" }
    )

    # Адрес сервера и токен вшиты в архив - оператору их вводить не нужно.
    $preset = (-not $Reconfigure) -and [bool]$d.preset_token
    if ($preset) { $defs = @($defs | Where-Object { $_.k -ne "backend_url" -and $_.k -ne "api_token" }) }
    $presetCam = (-not $Reconfigure) -and [bool]$d.preset_camera_password
    if ($presetCam) { $defs = @($defs | Where-Object { $_.k -ne "camera_password" }) }
    $findButton = $null

    $boxes = @{}
    $y = 14
    foreach ($def in $defs) {
        $label = New-Object System.Windows.Forms.Label
        $label.Text = $def.t
        $label.Location = New-Object System.Drawing.Point(18, $y)
        $label.Size = New-Object System.Drawing.Size(460, 22)
        $form.Controls.Add($label)
        $box = New-Object System.Windows.Forms.TextBox
        $box.Location = New-Object System.Drawing.Point(18, ($y + 24))
        $box.Size = New-Object System.Drawing.Size(462, 26)
        $box.Text = $def.v
        if ($def.secret) { $box.UseSystemPasswordChar = $true }
        if ($def.k -eq "camera_ip") {
            # рядом с IP - кнопка автопоиска камеры в сети
            $box.Size = New-Object System.Drawing.Size(340, 26)
            $findButton = New-Object System.Windows.Forms.Button
            $findButton.Text = "Найти камеру"
            $findButton.Location = New-Object System.Drawing.Point(366, ($y + 22))
            $findButton.Size = New-Object System.Drawing.Size(114, 30)
            $form.Controls.Add($findButton)
        }
        $form.Controls.Add($box)
        $hint = New-Object System.Windows.Forms.Label
        $hint.Text = $def.h
        $hint.ForeColor = [System.Drawing.Color]::Gray
        $hint.Font = New-Object System.Drawing.Font("Segoe UI", 8.5)
        $hint.Location = New-Object System.Drawing.Point(18, ($y + 52))
        $hint.Size = New-Object System.Drawing.Size(462, 18)
        $form.Controls.Add($hint)
        $boxes[$def.k] = $box
        $y += 76
    }

    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = $(if ($Reconfigure) { "Сохранить" } else { "Установить" })
    $ok.Location = New-Object System.Drawing.Point(262, ($y + 8))
    $ok.Size = New-Object System.Drawing.Size(110, 34)
    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = "Отмена"
    $cancel.Location = New-Object System.Drawing.Point(380, ($y + 8))
    $cancel.Size = New-Object System.Drawing.Size(100, 34)
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $form.Controls.Add($ok)
    $form.Controls.Add($cancel)
    $form.AcceptButton = $ok
    $form.CancelButton = $cancel
    $form.ClientSize = New-Object System.Drawing.Size(500, ($y + 56))

    $needSecrets = -not $Reconfigure
    $hasCam = [bool]$d.has_camera_secret
    $hasTok = [bool]$d.has_token_secret
    $knownMac = [string]$d.camera_mac
    if ($findButton) {
        $ipBox = $boxes["camera_ip"]
        $findButton.Add_Click({
            $findButton.Enabled = $false
            $findButton.Text = "Ищу..."
            $form.Refresh()
            try {
                $decision = Resolve-CameraSearch (Find-Cameras -KnownMac $knownMac)
                if ($decision.Ip) { $ipBox.Text = $decision.Ip }
                [void][System.Windows.Forms.MessageBox]::Show($decision.Text, "Поиск камеры", "OK", "Information")
            } finally {
                $findButton.Text = "Найти камеру"
                $findButton.Enabled = $true
            }
        }.GetNewClosure())
    }
    $ok.Add_Click({
        $v = @{}
        foreach ($key in $boxes.Keys) { $v[$key] = $boxes[$key].Text.Trim() }
        if ($preset) { $v.backend_url = [string]$d.backend_url; $v.api_token = [string]$d.preset_token }
        if ($presetCam) { $v.camera_password = [string]$d.preset_camera_password }
        $v.backend_url = $v.backend_url.TrimEnd("/")
        $need = $needSecrets -or -not ($hasCam -and $hasTok)
        $problem = Test-Settings $v ($needSecrets)
        if (-not $problem -and -not $needSecrets) {
            if (-not $hasCam -and [string]::IsNullOrEmpty($v.camera_password)) { $problem = "Введите пароль камеры" }
            if (-not $hasTok -and [string]::IsNullOrEmpty($v.api_token)) { $problem = "Введите токен доступа к серверу" }
        }
        if ($problem) {
            [void][System.Windows.Forms.MessageBox]::Show($problem, "Проверьте поля", "OK", "Warning")
            return
        }
        $form.Tag = $v
        $form.DialogResult = [System.Windows.Forms.DialogResult]::OK
        $form.Close()
    }.GetNewClosure())

    $result = $form.ShowDialog()
    if ($result -eq [System.Windows.Forms.DialogResult]::OK) { return $form.Tag }
    return $null
}

function Get-SilentSettings($d) {
    $c = Get-Content $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $s = @{
        backend_url = ([string]$c.backend_url).TrimEnd("/"); camera_ip = [string]$c.camera_ip
        camera_user = [string]$c.camera_user; stream_path = [string]$c.stream_path
        camera_code = [string]$c.camera_code
        camera_password = $env:ESP_INSTALL_CAMERA_PASSWORD; api_token = $env:ESP_INSTALL_API_TOKEN
    }
    $problem = Test-Settings $s $true
    if ($problem) { throw "Тихая установка: $problem" }
    return $s
}

# ------------------------------------------------------------------ шаги ----

function Step-Checks {
    Write-Step "Проверка компьютера"
    if (-not [Environment]::Is64BitOperatingSystem) { throw "Нужна 64-разрядная Windows" }
    Write-Ok ("Windows: " + (Get-CimInstance Win32_OperatingSystem).Caption)
    $cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1)
    $ramGb = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
    Write-Info ("Процессор: {0}, потоков: {1}; память: {2} ГБ" -f $cpu.Name.Trim(), $cpu.NumberOfLogicalProcessors, $ramGb)
    try {
        Add-Type -Namespace ESP -Name Cpu -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern bool IsProcessorFeaturePresent(uint feature);'
        if (-not [ESP.Cpu]::IsProcessorFeaturePresent(40)) {
            Write-Info "Процессор без AVX2 (старый). Библиотеки обычно работают, итог покажет проверка распознавания ниже."
        }
    } catch {}
    if ($ramGb -lt 6) { Write-Warn "Памяти меньше 6 ГБ - узел может работать медленно" }
    $free = [math]::Round((Get-PSDrive -Name ($InstallDir.Substring(0, 1))).Free / 1GB, 1)
    if ($free -lt 3) { throw "На диске $($InstallDir.Substring(0,1)): свободно $free ГБ, нужно не меньше 3 ГБ" }
    Write-Ok "Свободно на диске: $free ГБ"
    $offset = (Get-TimeZone).BaseUtcOffset.TotalHours
    if ($offset -ne 3) {
        Write-Warn "Часовой пояс компьютера не московский ($((Get-TimeZone).Id)). Время событий возьмётся с компьютера - выставьте московское время."
    } else {
        Write-Ok "Часовой пояс: московский"
    }
    if (-not $Reconfigure) {
        foreach ($url in "https://www.python.org/", "https://pypi.org/simple/pip/") {
            try { [void](Invoke-WebRequest -Uri $url -Method Head -UseBasicParsing -TimeoutSec 20) }
            catch { throw "Нет доступа в интернет к $url - установщику нужно скачать Python и библиотеки. $($_.Exception.Message)" }
        }
        Write-Ok "Интернет доступен"
    }
}

function Step-CopyFiles {
    Write-Step "Копирование файлов узла в $InstallDir"
    foreach ($dir in $InstallDir, $AppDir, $ToolsDir, $LogDir, (Join-Path $AppDir "captures")) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $src = Join-Path $PackageDir "app"
    foreach ($file in Get-ChildItem $src -File) {
        $dest = Join-Path $AppDir $file.Name
        if ($file.Name -eq "bays.toml" -and (Test-Path $dest)) { continue }  # настройки боксов не затираем
        Copy-Item $file.FullName $dest -Force
    }
    foreach ($file in Get-ChildItem (Join-Path $PackageDir "tools") -File) {
        Copy-Item $file.FullName (Join-Path $ToolsDir $file.Name) -Force
    }
    Copy-Item (Join-Path $PackageDir "install.ps1") (Join-Path $ToolsDir "install.ps1") -Force
    Copy-Item (Join-Path $PackageDir "uninstall.ps1") (Join-Path $ToolsDir "uninstall.ps1") -Force
    Copy-Item (Join-Path $PackageDir "requirements.lock.txt") (Join-Path $ToolsDir "requirements.lock.txt") -Force
    Copy-Item (Join-Path $PackageDir "VERSION") (Join-Path $InstallDir "VERSION") -Force
    Write-Ok ("Версия узла: " + (Get-Content (Join-Path $InstallDir "VERSION") -Raw).Trim())
}

function Step-Python {
    Write-Step "Python $PyVersion (переносной, в $PyDir)"
    if (-not (Test-Path $Py)) {
        $zip = Join-Path $env:TEMP "python-$PyVersion-embed-amd64.zip"
        Write-Info "Скачиваю (около 12 МБ)..."
        Download-File "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip" $zip
        # Распаковка напрямую через .NET: Expand-Archive в Windows PowerShell 5.1 на части систем падает
        # ("Cannot find an overload for ExtractToDirectory").
        if (Test-Path $PyDir) { Remove-Item $PyDir -Recurse -Force }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $PyDir)
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
    }
    # Включаем site-packages, чтобы работал pip и видна папка app с кодом узла.
    $pth = Join-Path $PyDir "python$PyShort._pth"
    Set-Content -Path $pth -Encoding ASCII -Value @("python$PyShort.zip", ".", "..\app", "Lib\site-packages", "import site")
    $version = (& $Py -c "import sys; print(sys.version.split()[0])")
    Write-Ok "Python $version"

    $pipCheck = Invoke-Native $Py @("-m", "pip", "--version") "pip-check"
    if ($pipCheck -ne 0) {
        Write-Info "Устанавливаю pip..."
        $getPip = Join-Path $env:TEMP "get-pip.py"
        Download-File "https://bootstrap.pypa.io/get-pip.py" $getPip
        $code = Invoke-Native $Py @($getPip, "--no-warn-script-location", "--disable-pip-version-check") "get-pip" -Dots
        Remove-Item $getPip -Force -ErrorAction SilentlyContinue
        if ($code -ne 0) { throw "Не удалось установить pip. Подробности: $LogDir\get-pip.*.txt" }
    }
    Write-Ok "pip готов"
}

function Step-Libraries {
    Write-Step "Библиотеки (OpenCV, распознавание номеров и др.) - 5-15 минут, окно не закрывайте"
    $lock = Join-Path $ToolsDir "requirements.lock.txt"
    $pipArgs = @("-m", "pip", "install", "--no-warn-script-location", "--disable-pip-version-check")
    $code = Invoke-Native $Py ($pipArgs + @("-r", $lock)) "pip-install" -Dots
    if ($code -ne 0) {
        Write-Warn "Точные версии не встали, пробую свежие (подробности: $LogDir\pip-install.*.txt)"
        $code = Invoke-Native $Py ($pipArgs + @("-r", (Join-Path $AppDir "requirements.txt"))) "pip-install2" -Dots
        if ($code -ne 0) { throw "Не удалось установить библиотеки. Подробности: $LogDir\pip-install2.*.txt" }
    }
    $probe = "import cv2, numpy, onnxruntime, httpx, keyring, dotenv, fast_plate_ocr, open_image_models; print('imports-ok')"
    $code = Invoke-Native $Py @("-c", $probe) "import-check" $AppDir
    if ($code -ne 0 -and ((Read-Log "import-check") -match "DLL load failed|VCRUNTIME|MSVCP")) {
        Write-Info "Не хватает системной библиотеки Microsoft Visual C++. Устанавливаю (Windows спросит подтверждение)..."
        $redist = Join-Path $env:TEMP "vc_redist.x64.exe"
        Download-File "https://aka.ms/vs/17/release/vc_redist.x64.exe" $redist
        Start-Process -FilePath $redist -ArgumentList "/install", "/quiet", "/norestart" -Verb RunAs -Wait
        $code = Invoke-Native $Py @("-c", $probe) "import-check" $AppDir
    }
    if ($code -ne 0) { throw "Библиотеки установлены, но не запускаются: $(Read-Log 'import-check')" }
    Write-Ok "Все библиотеки на месте"
}

function Step-Secrets($s) {
    Write-Step "Настройки и пароли"
    $envText = "CAMERA_IP=$($s.camera_ip)`nCAMERA_USER=$($s.camera_user)`nCAMERA_STREAM_PATH=$($s.stream_path)`nESP_BACKEND_URL=$($s.backend_url)`n"
    if ($s.camera_mac) { $envText += "CAMERA_MAC=$($s.camera_mac)`n" }
    Write-Utf8NoBom (Join-Path $AppDir ".env") $envText
    Write-Ok "Файл app\.env записан (паролей в нём нет)"

    $tomlPath = Join-Path $AppDir "bays.toml"
    if (-not (Test-Path $tomlPath)) {
        Copy-Item (Join-Path $PackageDir "app\bays.toml") $tomlPath -Force
    }
    $toml = [IO.File]::ReadAllText($tomlPath, [Text.Encoding]::UTF8)
    $toml = Set-TomlValue $toml "ip" $s.camera_ip
    $toml = Set-TomlValue $toml "user" $s.camera_user
    $toml = Set-TomlValue $toml "stream_path" $s.stream_path
    $toml = Set-TomlValue $toml "id" $s.camera_code
    $toml = Set-TomlValue $toml "camera_id" $s.camera_code
    Write-Utf8NoBom $tomlPath $toml
    Write-Ok "Файл app\bays.toml обновлён (камера $($s.camera_code), $($s.camera_ip))"

    $env:ESP_I_CAMUSER = $s.camera_user
    $env:ESP_I_CAMPASS = $s.camera_password
    $env:ESP_I_TOKEN = $s.api_token
    try {
        $snippet = @(
            "import os, keyring",
            "u = os.environ['ESP_I_CAMUSER']",
            "p = os.environ.get('ESP_I_CAMPASS') or ''",
            "t = os.environ.get('ESP_I_TOKEN') or ''",
            "p and keyring.set_password('$KeyringCamera', u, p)",
            "t and keyring.set_password('$KeyringBackend', 'api', t)",
            "assert keyring.get_password('$KeyringCamera', u), 'camera password missing'",
            "assert keyring.get_password('$KeyringBackend', 'api'), 'token missing'",
            "print('secrets-ok')"
        ) -join "; "
        $code = Invoke-Native $Py @("-c", $snippet) "secrets"
        if ($code -ne 0) { throw "Не удалось сохранить пароли в Диспетчер учётных данных: $(Read-Log 'secrets')" }
    } finally {
        Remove-Item Env:\ESP_I_CAMUSER, Env:\ESP_I_CAMPASS, Env:\ESP_I_TOKEN -ErrorAction SilentlyContinue
    }
    Write-Ok "Пароль камеры и токен сохранены в Диспетчере учётных данных Windows"
}

function Step-Models {
    Write-Step "Модели распознавания номеров (скачиваются один раз)"
    $code = Invoke-Native $Py @("-c", "from plate_pipeline import PlatePipeline; PlatePipeline(); print('models-ok')") "models" $AppDir -Dots
    if ($code -ne 0) {
        Write-Bad "Модели не загрузились: $((Read-Log 'models').Trim())"
        return
    }
    Write-Ok "Модели готовы"
    # Детектор машин (второй голос при выезде, ~36 МБ). Не получилось скачать - не страшно: узел
    # скачает при запуске, а без модели подтверждает выезд только по номеру.
    $code = Invoke-Native $Py @("-c", "import vehicle_presence as v; p = v.ensure_model(); print(vehicle-model-ok if p else vehicle-model-missing)") "vehicle-model" $AppDir -Dots
    if ($code -eq 0 -and (Read-Log "vehicle-model") -match "vehicle-model-ok") {
        Write-Ok "Детектор машин готов (проверка выезда кадром)"
    } else {
        Write-Warn "Детектор машин не скачался: выезд будет подтверждаться только по номеру, узел повторит попытку при запуске"
    }
}

function Step-SelfTest {
    Write-Step "Проверка: камера, кадр, сервер, распознавание"
    $code = Invoke-Native $Py @("selftest.py") "selftest" $AppDir -Dots
    $lines = (Read-Log "selftest") -split "`r?`n" | Where-Object { $_ -match '^(OK|WARN|FAIL)\|' }
    foreach ($line in $lines) {
        $p = $line.Split("|", 3)
        $text = "{0}  ({1})" -f $p[1], $p[2]
        switch ($p[0]) {
            "OK" { Write-Ok $text }
            "WARN" { Write-Warn $text }
            default { Write-Bad $text }
        }
    }
    if (-not $lines) { Write-Bad "Проверка не отработала: $((Read-Log 'selftest').Trim())" }
}

function Step-Autostart {
    Write-Step "Автозапуск при входе в Windows"
    $startup = [Environment]::GetFolderPath("Startup")
    $startupLink = Join-Path $startup "ESP Camera Node.lnk"
    $registered = $false
    if (-not $SkipTask) {
        try {
            $user = "$env:USERDOMAIN\$env:USERNAME"
            $action = New-ScheduledTaskAction -Execute $Pyw -Argument ('"{0}"' -f (Join-Path $AppDir "node_runner.py")) -WorkingDirectory $AppDir
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
            $trigger.Delay = "PT30S"   # даём сети подняться
            $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
                -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
            $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
            Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
                -Description "Узел видеоконтроля ESP (камера, распознавание номеров)" -Force | Out-Null
            $registered = $true
            Write-Ok "Задание «$TaskName» создано в Планировщике заданий (запуск через 30 с после входа)"
            if (Test-Path $startupLink) { Remove-Item $startupLink -Force }
        } catch {
            Write-Info "Планировщик заданий не дал создать задание ($($_.Exception.Message)), использую папку «Автозагрузка»"
        }
    }
    if ($SkipTask) {
        Write-Info "Автозапуск пропущен (-SkipTask)"
    } elseif (-not $registered) {
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($startupLink)
        $link.TargetPath = $Pyw
        $link.Arguments = ('"{0}"' -f (Join-Path $AppDir "node_runner.py"))
        $link.WorkingDirectory = $AppDir
        $link.WindowStyle = 7
        $link.Save()
        Write-Ok "Ярлык автозапуска создан в папке «Автозагрузка»"
    }
}

function Step-Shortcuts {
    Write-Step "Ярлыки на рабочем столе"
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shell = New-Object -ComObject WScript.Shell
    $items = @(
        @{ n = "ESP Камера - Состояние"; exe = "powershell.exe"; a = "-NoProfile -ExecutionPolicy Bypass -File `"$ToolsDir\status.ps1`""; d = "Работает ли узел, связь с камерой и сервером" },
        @{ n = "ESP Камера - Перезапустить"; exe = "powershell.exe"; a = "-NoProfile -ExecutionPolicy Bypass -File `"$ToolsDir\restart.ps1`""; d = "Перезапуск узла" },
        @{ n = "ESP Камера - Настройки"; exe = "powershell.exe"; a = "-NoProfile -ExecutionPolicy Bypass -File `"$ToolsDir\install.ps1`" -Reconfigure"; d = "Сменить камеру, пароли, адрес сервера" },
        @{ n = "ESP Камера - Журнал"; exe = "explorer.exe"; a = "`"$LogDir`""; d = "Папка с журналами узла" },
        @{ n = "ESP Камера - Журнал для разработчика"; exe = "powershell.exe"; a = "-NoProfile -ExecutionPolicy Bypass -File `"$ToolsDir\collect-diagnostics.ps1`""; d = "Собрать один файл с диагностикой, чтобы переслать разработчику" }
    )
    foreach ($item in $items) {
        $link = $shell.CreateShortcut((Join-Path $desktop ($item.n + ".lnk")))
        $link.TargetPath = $item.exe
        $link.Arguments = $item.a
        $link.WorkingDirectory = $ToolsDir
        $link.Description = $item.d
        $link.Save()
    }
    Write-Ok "Создано ярлыков: $($items.Count)"
}

function Step-Power {
    Write-Step "Электропитание: компьютер не должен засыпать"
    $a = Invoke-Native "powercfg.exe" @("/change", "standby-timeout-ac", "0") "power1"
    $b = Invoke-Native "powercfg.exe" @("/change", "hibernate-timeout-ac", "0") "power2"
    if ($a -eq 0 -and $b -eq 0) { Write-Ok "Сон и гибернация от сети отключены" }
    else { Write-Warn "Не удалось отключить сон автоматически: Параметры - Система - Питание - Сон - «Никогда»" }

    # Если компьютер подключён по Wi-Fi: адаптеру нельзя экономить энергию, иначе связь с камерой и
    # сервером периодически рвётся (режим «Максимальная производительность» беспроводного адаптера).
    $wifi = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq "Up" -and ($_.PhysicalMediaType -match "802.11|Native 802.11" -or $_.InterfaceDescription -match "Wireless|Wi-?Fi|WLAN") })
    if ($wifi.Count -gt 0) {
        $c = Invoke-Native "powercfg.exe" @("/setacvalueindex", "SCHEME_CURRENT", "19cbb8fa-5279-450e-9fac-8a3d5fedd0c1", "12bbebe6-58d6-4636-95bb-3217ef867c1a", "0") "power-wifi1"
        $d = Invoke-Native "powercfg.exe" @("/setactive", "SCHEME_CURRENT") "power-wifi2"
        if ($c -eq 0 -and $d -eq 0) { Write-Ok "Wi-Fi адаптер: энергосбережение отключено (максимальная производительность)" }
        else { Write-Info "Wi-Fi: энергосбережение адаптера отключить не удалось, при обрывах связи сделайте это в Диспетчере устройств" }
        Write-Info "Компьютер подключён по Wi-Fi. Для пилота с одной камерой это нормально, для 5 камер подключите его кабелем."
    }
}

function Step-StartAndVerify {
    Write-Step "Запуск узла"
    Stop-Node
    $since = Get-Date
    Start-Node
    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 2
        $log = Join-Path $LogDir "node.log"
        if (Test-Path $log) {
            # Только строки, написанные после запуска (в журнале могут быть записи прошлых запусков).
            $fresh = Get-Content $log -Tail 60 -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object {
                $_.Length -gt 19 -and $_ -match "узел запущен, бэкенд" -and
                [datetime]::ParseExact($_.Substring(0, 19), "yyyy-MM-dd HH:mm:ss", $null) -ge $since.AddSeconds(-2)
            }
            if ($fresh) { $ok = $true; break }
        }
    }
    if ($ok) { Write-Ok "Узел запущен и работает (журнал: $LogDir\node.log)" }
    else { Write-Bad "Узел не подтвердил запуск за 2 минуты. Посмотрите журнал: $LogDir\node.log" }
}

# ----------------------------------------------------------------- запуск ----

try {
    Get-ChildItem -Path $PackageDir -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $script:StepLog = Join-Path $LogDir ("install-steps-{0:yyyyMMdd-HHmmss}.log" -f (Get-Date))
    Log-Line ("Запуск установщика: параметры Reconfigure={0}, InstallDir={1}, Silent={2}" -f $Reconfigure, $InstallDir, $Silent)
    try { Start-Transcript -Path (Join-Path $LogDir ("install-{0:yyyyMMdd-HHmmss}.log" -f (Get-Date))) -Force | Out-Null } catch {}

    Write-Host "================================================" -ForegroundColor Cyan
    $version = if (Test-Path (Join-Path $PackageDir "VERSION")) { (Get-Content (Join-Path $PackageDir "VERSION") -Raw).Trim() } else { "?" }
    $title = if ($Reconfigure) { "Настройка узла видеоконтроля ESP" } else { "Установка узла видеоконтроля ESP (версия $version)" }
    Write-Host ("  " + $title) -ForegroundColor Cyan
    Write-Host "================================================" -ForegroundColor Cyan

    if ($Reconfigure) {
        if (-not (Test-Path $Py)) { throw "Узел ещё не установлен: запустите Install.bat" }
        $PackageDir = $InstallDir   # defaults.json и шаблоны берём из установленной копии
    }

    Step-Checks

    Write-Step "Параметры"
    $existing = Get-ExistingSettings
    if ($Silent) { $settings = Get-SilentSettings $existing }
    else {
        # Камера могла получить в этой сети другой адрес - ищем её сами (по MAC) и подставляем в окно.
        Write-Info "Ищу камеру в локальной сети..."
        try {
            $decision = Resolve-CameraSearch (Find-Cameras -KnownMac ([string]$existing.camera_mac))
            # При смене настроек подменяем адрес только если камера опознана по MAC (а не «единственное устройство»).
            $sure = $decision.Text -like "Камера найдена по MAC*"
            if ($decision.Ip -and ($sure -or -not $Reconfigure)) { $existing.camera_ip = $decision.Ip; Write-Ok $decision.Text }
            else { Write-Info $decision.Text }
        } catch { Write-Info "Автопоиск камеры не сработал: $($_.Exception.Message)" }
        Write-Info "Заполните окно с настройками (оно могло открыться за этим окном)."
        $settings = Show-SetupForm $existing
        if (-not $settings) { Write-Host "Отменено." -ForegroundColor Yellow; return }
    }
    # MAC камеры запоминаем: по нему её находят после смены сети или адреса.
    $settings.camera_mac = [string]$existing.camera_mac
    if (-not $settings.camera_mac) {
        $arpLine = (& arp.exe -a $settings.camera_ip 2>$null) | Where-Object { $_ -match '([0-9a-fA-F]{2}(-[0-9a-fA-F]{2}){5})' } | Select-Object -First 1
        if ($arpLine -match '([0-9a-fA-F]{2}(-[0-9a-fA-F]{2}){5})') { $settings.camera_mac = $Matches[1].Replace("-", ":").ToUpper() }
    }
    Write-Ok "Камера $($settings.camera_ip), код $($settings.camera_code), сервер $($settings.backend_url)"

    Stop-Node
    if ($Reconfigure) {
        Step-Secrets $settings
        if (-not $SkipSelfTest) { Step-SelfTest }
        Step-StartAndVerify
    } else {
        Step-CopyFiles
        Step-Python
        Step-Libraries
        Step-Secrets $settings
        Step-Models
        if (-not $SkipSelfTest) { Step-SelfTest }
        Step-Autostart
        if (-not $SkipShortcuts) { Step-Shortcuts }
        if (-not $SkipPower) { Step-Power }
        Step-StartAndVerify
    }

    # Файл с вшитым токеном больше не нужен: токен уже в Диспетчере учётных данных.
    if (-not $Reconfigure) { Remove-Item (Join-Path $PackageDir "defaults.json") -Force -ErrorAction SilentlyContinue }

    Write-Host ""
    Write-Host "================================================" -ForegroundColor Cyan
    $errors = @($script:Problems | Where-Object { $_ -like "ОШИБКА*" })
    if ($errors.Count -eq 0) {
        Write-Host "  ГОТОВО. Узел работает." -ForegroundColor Green
        $summary = "Узел установлен и запущен.`n`nКамера: $($settings.camera_ip)`nСервер: $($settings.backend_url)`n`nНа рабочем столе появились ярлыки «ESP Камера»: Состояние, Перезапустить, Настройки, Журнал."
        if ($script:Problems.Count -gt 0) { $summary += "`n`nЗамечания:`n" + ($script:Problems -join "`n") }
        Show-Message $summary "ESP Камера - готово"
        $snap = Join-Path $AppDir "captures\install_test.jpg"
        if (-not $Silent -and (Test-Path $snap)) { Start-Process $snap }
    } else {
        Write-Host "  Установлено, но есть ошибки:" -ForegroundColor Yellow
        $errors | ForEach-Object { Write-Host ("   - " + $_) -ForegroundColor Yellow }
        Write-Host "  Исправьте через ярлык «ESP Камера - Настройки» и проверьте «Состояние»." -ForegroundColor Yellow
        Write-Host "  Собираю файл диагностики для разработчика..." -ForegroundColor Yellow
        $diag = Invoke-Diagnostics
        $diagText = if ($diag) { "`n`nФайл для разработчика (пришлите его): $diag" } else { "`n`nЖурнал: $LogDir" }
        if ($diag) { Write-Host ("  Файл для разработчика: " + $diag) -ForegroundColor Yellow }
        Show-Message ("Установка завершена с ошибками:`n`n" + ($script:Problems -join "`n") + "`n`nИсправить: ярлык «ESP Камера - Настройки»." + $diagText) "ESP Камера - есть ошибки" "Warning"
    }
    Write-Host "================================================" -ForegroundColor Cyan
    exit $(if ($errors.Count -eq 0) { 0 } else { 2 })
} catch {
    Write-Host ""
    Write-Host ("ОШИБКА УСТАНОВКИ: " + $_.Exception.Message) -ForegroundColor Red
    Write-Host "Журнал: $LogDir" -ForegroundColor Red
    $failure = $_.Exception.Message
    Log-Line ("ПРЕРВАНО: " + $failure + " | " + $_.ScriptStackTrace)
    $diag = Invoke-Diagnostics
    $diagText = if ($diag) { "`n`nФайл для разработчика (пришлите его): $diag" } else { "`n`nЖурнал: $LogDir`nПришлите содержимое этой папки разработчику." }
    if ($diag) { Write-Host ("Файл для разработчика: " + $diag) -ForegroundColor Red }
    Show-Message ("Установка прервана:`n`n" + $failure + $diagText) "ESP Камера - ошибка" "Error"
    exit 1
} finally {
    try { Stop-Transcript | Out-Null } catch {}
}
