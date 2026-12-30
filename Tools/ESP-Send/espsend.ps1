# ESP Send: espsend://open?m=<manifest url>&phone=<digits>&app=telegram|whatsapp
# Downloads the videos listed in the manifest, puts the files on the clipboard (Ctrl+V in Telegram)
# and opens the Telegram (or WhatsApp) chat with the phone number. Only servers listed in hosts.txt are trusted.
param([string]$Link)
$ErrorActionPreference = 'Stop'
$home_ = Join-Path $env:LOCALAPPDATA 'ESP-Send'
$logFile = Join-Path $home_ 'espsend.log'
$dryRun = [bool]$env:ESP_SEND_DRYRUN
function Write-Log([string]$text) {
    try { Add-Content -Path $logFile -Value ('{0} {1}' -f (Get-Date -Format s), $text) } catch { }
}
function Show-Note([string]$title, [string]$text) {
    if ($dryRun) { Write-Log "note: $title - $text"; return }
    try {
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $icon = New-Object System.Windows.Forms.NotifyIcon
        $icon.Icon = [System.Drawing.SystemIcons]::Information
        $icon.Visible = $true
        $icon.ShowBalloonTip(10000, $title, $text, 'Info')
        Start-Sleep -Seconds 11
        $icon.Dispose()
    } catch { }
}

try {
    Add-Type -AssemblyName System.Web
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $uri = [Uri]$Link
    if ($uri.Scheme -ne 'espsend') { throw 'not an espsend link' }
    $query = [System.Web.HttpUtility]::ParseQueryString($uri.Query)
    $manifest = [Uri]$query['m']
    $phone = ($query['phone'] -replace '\D', '')
    $app = if ($query['app'] -eq 'whatsapp') { 'whatsapp' } else { 'telegram' }

    $hosts = @(Get-Content -Path (Join-Path $home_ 'hosts.txt') | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ })
    if ($hosts -notcontains $manifest.Host.ToLower()) { throw "server not allowed: $($manifest.Host)" }
    $local = @('localhost', '127.0.0.1') -contains $manifest.Host.ToLower()
    if ($manifest.Scheme -ne 'https' -and -not $local) { throw 'https required' }

    $list = Invoke-RestMethod -Uri $manifest -UseBasicParsing
    $folder = Join-Path ([IO.Path]::GetTempPath()) ('ESP-video\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $paths = @()
    foreach ($item in $list.files) {
        $name = [Uri]::UnescapeDataString([string]$item.name)
        $name = ($name -replace '[\\/:*?"<>|]', '_')
        if (-not $name) { $name = 'video.mp4' }
        $dest = Join-Path $folder $name
        $base = '{0}://{1}' -f $manifest.Scheme, $manifest.Authority
        Invoke-WebRequest -Uri ($base + $item.path) -OutFile $dest -UseBasicParsing
        $paths += $dest
    }
    if (-not $paths) { throw 'no files' }
    Set-Clipboard -Path $paths
    Write-Log ('ok app={3} files={0} folder={1} phone={2}' -f $paths.Count, $folder, $phone, $app)

    # Old temp folders (older than a day) are removed.
    Get-ChildItem -Path (Join-Path ([IO.Path]::GetTempPath()) 'ESP-video') -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1) } |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

    if ($phone -match '^\d{10,15}$' -and -not $dryRun) {
        if ($app -eq 'whatsapp') {
            try { Start-Process ('whatsapp://send?phone=' + $phone) }
            catch { Start-Process ('https://wa.me/' + $phone) }  # WhatsApp Desktop is not installed: web version
        } else {
            Start-Process ('tg://resolve?phone=' + $phone)
        }
    }
    $title = 'ESP: видео в буфере обмена'
    $appName = if ($app -eq 'whatsapp') { 'WhatsApp' } else { 'Telegram' }
    $text = 'В чате ' + $appName + ' нажмите Ctrl+V, затем Enter. Файлов: ' + $paths.Count
    Show-Note $title $text
} catch {
    Write-Log ('error: ' + $_.Exception.Message)
    Show-Note 'ESP Send' ('Error: ' + $_.Exception.Message)
}
