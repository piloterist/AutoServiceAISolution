# Records real entries/exits of the bays as short video clips (for tuning plate-reading thresholds).
# ASCII only on purpose. The camera node is NOT touched or restarted: this only reads the node log
# and opens its own extra RTSP connections to the cameras.
#
#   Run-RecordClips.ps1                       all cameras, 72 hours (3 days)
#   Run-RecordClips.ps1 -Hours 8              shorter
#   Run-RecordClips.ps1 -Cameras cam2,cam4    only these cameras
#   Run-RecordClips.ps1 -NoDisk               do not upload clips to Yandex.Disk (keep them on this PC)
#   Ctrl+C stops it.

param(
    [string]$Root = "C:\ESP-Camera",
    [double]$Hours = 72,
    [string]$Cameras = "",
    [switch]$NoDisk
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$App = Join-Path $Root "app"
$Py = Join-Path $Root "python\python.exe"
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

if (-not (Test-Path $Py)) { Say "ERROR: $Py not found (is the node installed in $Root ?)" Red; exit 1 }
if (-not (Test-Path (Join-Path $Root "logs\node.log"))) { Say "ERROR: node log $Root\logs\node.log not found - is the node running?" Red; exit 1 }
Copy-Item (Join-Path $Here "record_clips.py") (Join-Path $App "record_clips.py") -Force
Copy-Item (Join-Path $Here "video_upload_test.py") (Join-Path $App "video_upload_test.py") -Force

# ffmpeg: the video test already put it in tools\ffmpeg; otherwise one from PATH.
$ffmpeg = $null
$cmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($cmd) { $ffmpeg = $cmd.Source }
$local = Join-Path $Root "tools\ffmpeg\ffmpeg.exe"
if (-not $ffmpeg -and (Test-Path $local)) { $ffmpeg = $local }
if (-not $ffmpeg) {
    Say "ffmpeg not found - downloading the official 'essentials' build (about 90 MB)..." Cyan
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $zipUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    $tmp = Join-Path $env:TEMP "esp-ffmpeg"
    New-Item -ItemType Directory -Force $tmp | Out-Null
    $zip = Join-Path $tmp "ffmpeg.zip"
    Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing
    $expected = ((Invoke-WebRequest -Uri "$zipUrl.sha256" -UseBasicParsing).Content.ToString().Trim() -split "\s+")[0]
    $actual = (Get-FileHash $zip -Algorithm SHA256).Hash
    if ($expected.ToLower() -ne $actual.ToLower()) { Say "ERROR: ffmpeg archive checksum mismatch - not using it." Red; exit 1 }
    Say "Checksum OK"
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $bin = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    if (-not $bin) { Say "ERROR: ffmpeg.exe not found in the archive" Red; exit 1 }
    New-Item -ItemType Directory -Force (Split-Path $local) | Out-Null
    Copy-Item $bin.FullName $local -Force
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    $ffmpeg = $local
}
Say "ffmpeg: $ffmpeg"

# Free space check: segments take a few GB (limit 12 GB, old ones are deleted automatically).
$drive = (Get-Item $Root).PSDrive
$freeGb = [math]::Round($drive.Free / 1GB, 1)
Say "Free space on $($drive.Name): $freeGb GB"
if ($freeGb -lt 20) { Say "WARNING: less than 20 GB free. Clips and segments need up to ~15 GB." Yellow }

# Yandex.Disk token (optional; the same encrypted file the video test uses).
Remove-Item Env:\YADISK_TOKEN -ErrorAction SilentlyContinue
if (-not $NoDisk) {
    $tokenFile = Join-Path $env:APPDATA "ESP\yadisk_token.dat"
    if (Test-Path $tokenFile) {
        $secure = (Get-Content $tokenFile) | ConvertTo-SecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        $env:YADISK_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        Say "Yandex.Disk: clips will be uploaded to /esp-video-clips/<date>/"
    } else {
        Say "No Yandex.Disk token saved: clips stay on this PC in $Root\video-clips" Yellow
    }
}

$argsList = @("-u", (Join-Path $App "record_clips.py"), "--hours", $Hours, "--ffmpeg", $ffmpeg)
if ($Cameras) { $argsList += @("--cameras", $Cameras) }
Say ("Started at {0:HH:mm:ss} for {1} h. Do not close this window; Ctrl+C stops it." -f (Get-Date), $Hours) Cyan
Set-Location $App
$ErrorActionPreference = "Continue"
& $Py @argsList
Remove-Item Env:\YADISK_TOKEN -ErrorAction SilentlyContinue
Say "Clips: $Root\video-clips\<date>\  (each clip has a .txt with the event)" Green
