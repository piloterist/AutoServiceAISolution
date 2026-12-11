# Keep-RemoteSession.ps1 - runs on OUR server (the PC with auto-logon), started by the task made with
# Install-KeepSessionTask.ps1 every hour at :50.
#
# Idea: the export is done by the tasks that live on 5Systems (they run only while the user 5S\U036009 is logged
# in there). This script only makes sure that such a session exists - it opens an RDP connection to 5Systems
# and keeps it open. It NEVER takes over a session somebody else is using:
#   * the age of the last package comes from our backend (GET /api/v1/import/last-batch);
#   * a fresh package (younger than -FreshMinutes) means a session with the export task is alive there
#     (maybe a person's) -> we do nothing;
#   * the check cannot be made (no network, backend error) -> we do nothing (safe side);
#   * no fresh package -> we connect and hold the session.
# While connected we watch the link: if it is lost (somebody logged in as this user and took the session,
# or 5Systems closed it) we close our window and the next run decides again.
# ASCII only (survives copy/paste through RDP).
param(
    [string]$RdpHost = 'dc1.5systems.ru',
    [int]$RdpPort = 16139,
    [string]$RdpUser = '5S\U036009',
    [string]$BackendUrl = 'https://piloterist-autoserviceaisolution-8706.twc1.net',
    [string]$Python = 'C:\ESP-Camera\python\python.exe',   # the node's Python (it has keyring with the backend token)
    [int]$FreshMinutes = 75,
    [int]$LostLinkChecks = 3,                               # this many 30-second checks without a link -> close
    [switch]$Force                                          # test: skip the package-age check
)

$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:APPDATA 'EspRemoteExport'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$logFile = Join-Path $dir 'keep-session.log'
$rdpFile = Join-Path $dir 'keep.rdp'
$thumbFile = Join-Path $dir 'rdp-cert-thumbprint.txt'

function Log([string]$text) { Add-Content -Path $logFile -Value ('{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $text) }
if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 300KB)) { Get-Content $logFile -Tail 1000 | Set-Content $logFile }

function Get-KeepProcess {
    Get-CimInstance Win32_Process -Filter "Name='mstsc.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*keep.rdp*' } | Select-Object -First 1
}

try {
    if (Get-KeepProcess) { exit 0 }   # our window is already open

    if (-not $Force) {
        # Age of the last package (minutes) through the node's Python + the token saved by the node installer.
        $code = "import json,sys,urllib.request,keyring; t=keyring.get_password('esp-backend','api'); " +
                "r=urllib.request.Request(sys.argv[1].rstrip('/')+'/api/v1/import/last-batch',headers={'Authorization':'Bearer '+t}); " +
                "print(json.load(urllib.request.urlopen(r,timeout=30)).get('age_minutes'))"
        $out = & $Python -c $code $BackendUrl 2>&1 | Out-String
        $ageText = $out.Trim()
        $age = 0.0
        if (-not [double]::TryParse($ageText, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$age)) {
            Log "skipped: cannot tell the age of the last package ('$($ageText -replace '\s+', ' ')'); not touching 5Systems"
            exit 0
        }
        if ($age -lt $FreshMinutes) {
            Log ("skipped: last package {0:N0} min ago - the session on 5Systems is alive, not touching it" -f $age)
            exit 0
        }
        Log ("last package {0:N0} min ago - no live export session, connecting" -f $age)
    }
    else { Log 'forced start (age check skipped)' }

    $lines = @(
        "full address:s:${RdpHost}:$RdpPort",
        "username:s:$RdpUser",
        'prompt for credentials:i:0',
        'promptcredentialonce:i:0',
        'authentication level:i:0',
        'enablecredsspsupport:i:1',
        'gatewayusagemethod:i:0',
        'screen mode id:i:1',
        'desktopwidth:i:1024',
        'desktopheight:i:768',
        'session bpp:i:16',
        'audiomode:i:2',
        'redirectclipboard:i:0',
        'redirectprinters:i:0',
        'redirectdrives:i:0',
        'redirectcomports:i:0',
        'redirectsmartcards:i:0',
        'redirectwebauthn:i:0',
        'autoreconnection enabled:i:0',
        'disable wallpaper:i:1',
        'disable themes:i:1',
        'disable menu anims:i:1',
        'disable full window drag:i:1',
        'bitmapcachepersistenable:i:0'
    )
    Set-Content -Path $rdpFile -Value $lines -Encoding ASCII
    # Sign the file with our own certificate (Install-KeepSessionTask.ps1 trusts it): no "unknown publisher" window.
    if (Test-Path $thumbFile) {
        $thumb = (Get-Content $thumbFile -Raw).Trim()
        $sign = & rdpsign.exe /sha256 $thumb $rdpFile 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) { Log "warning: rdpsign failed: $($sign.Trim())" }
    }
    else { Log 'warning: no certificate thumbprint file - Windows may show the "unknown publisher" window' }

    $p = Start-Process -FilePath 'mstsc.exe' -ArgumentList ('"{0}"' -f $rdpFile) -PassThru
    Log "mstsc started (pid $($p.Id)), holding the session"
    $lost = 0
    while (-not $p.HasExited) {
        Start-Sleep -Seconds 30
        $p.Refresh()
        if ($p.HasExited) { break }
        $link = Get-NetTCPConnection -OwningProcess $p.Id -RemotePort $RdpPort -State Established -ErrorAction SilentlyContinue
        if ($link) { $lost = 0 } else { $lost++ }
        if ($lost -ge $LostLinkChecks) {
            Log 'link to 5Systems is gone (the session was taken or closed there): closing our window'
            try { $p.Kill() } catch { }
            break
        }
    }
    Log 'session window closed'
}
catch { Log ('error: ' + $_.Exception.Message) }
