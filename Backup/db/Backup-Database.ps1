# ESP database backup: pg_dump -> check -> Yandex.Disk (Backups/db), keeps the newest N copies.
# ASCII only on purpose (Cyrillic breaks when files are copied through clipboards/messengers).
#
# Run by the scheduled task "ESP DB Backup" every night; can be started by hand:
#   powershell -ExecutionPolicy Bypass -File C:\ESP-Backup\Backup-Database.ps1
# Settings: C:\ESP-Backup\backup.env (DATABASE_URL=..., optional YANDEX_DISK_TOKEN=...). Without the token in
# the file it is read from the database (Settings -> telephony, the same token the site uses).

param(
    [string]$Root = "C:\ESP-Backup",
    [int]$Keep = 30,
    [string]$Folder = "disk:/Backups/db",
    [switch]$NoUpload     # test only: make and check the dump, do not touch Yandex.Disk
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Bin = Join-Path $Root "pgsql\bin"
$LogDir = Join-Path $Root "logs"
$TmpDir = Join-Path $Root "tmp"
New-Item -ItemType Directory -Force -Path $LogDir, $TmpDir | Out-Null
$LogFile = Join-Path $LogDir ("backup-{0:yyyyMM}.log" -f (Get-Date))

function Log([string]$text) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $text
    Add-Content -Path $LogFile -Value $line
    Write-Host $line
}

function Read-EnvFile([string]$path) {
    $result = @{}
    foreach ($line in Get-Content $path -Encoding UTF8) {
        if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
        $key, $value = $line.Split('=', 2)
        $result[$key.Trim()] = $value.Trim().Trim('"')
    }
    return $result
}

$dump = $null
try {
    $cfg = Read-EnvFile (Join-Path $Root "backup.env")
    if (-not $cfg.ContainsKey("DATABASE_URL")) { throw "DATABASE_URL is missing in backup.env" }
    if ($cfg["DATABASE_URL"] -notmatch '^postgres(?:ql)?(?:\+\w+)?://([^:/@]+):([^@]*)@([^:/]+)(?::(\d+))?/([^?]+)(?:\?(.*))?$') {
        throw "DATABASE_URL has an unexpected format"
    }
    $dbUser = [uri]::UnescapeDataString($Matches[1])
    $env:PGPASSWORD = [uri]::UnescapeDataString($Matches[2])
    $dbHost = $Matches[3]
    $dbPort = if ($Matches[4]) { $Matches[4] } else { "5432" }
    $dbName = $Matches[5]
    $query = $Matches[6]
    $env:PGSSLMODE = if ($query -and $query -match 'sslmode=(\w[\w-]*)') { $Matches[1] } else { "prefer" }

    $stamp = Get-Date -Format "yyyyMMdd_HHmm"
    $name = "autoservice_$stamp.dump"
    $dump = Join-Path $TmpDir $name

    Log "pg_dump start ($dbHost`:$dbPort/$dbName)"
    & (Join-Path $Bin "pg_dump.exe") -h $dbHost -p $dbPort -U $dbUser -d $dbName -Fc -Z 6 --no-owner --no-privileges -f $dump
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed, exit code $LASTEXITCODE" }
    $size = (Get-Item $dump).Length
    if ($size -lt 100KB) { throw "dump is suspiciously small: $size bytes" }

    # The file must be readable as a PostgreSQL archive and contain the main tables.
    $toc = & (Join-Path $Bin "pg_restore.exe") --list $dump
    if ($LASTEXITCODE -ne 0) { throw "pg_restore --list failed, the dump is damaged" }
    $tables = @($toc | Where-Object { $_ -match ' TABLE DATA ' }).Count
    if ($tables -lt 10) { throw "dump has only $tables tables with data" }
    Log ("dump ok: {0:N1} MB, {1} tables" -f ($size / 1MB), $tables)

    if ($NoUpload) { Log "NoUpload: skipped Yandex.Disk"; return }

    $token = $cfg["YANDEX_DISK_TOKEN"]
    if (-not $token) {
        $token = (& (Join-Path $Bin "psql.exe") -h $dbHost -p $dbPort -U $dbUser -d $dbName -t -A -c "select yandex_disk_token from telephony_settings limit 1").Trim()
        if (-not $token) { throw "no Yandex.Disk token (backup.env or telephony_settings)" }
    }
    $api = "https://cloud-api.yandex.net/v1/disk"
    $headers = @{ Authorization = "OAuth $token" }

    # folders: Backups, Backups/db (409 = already exists)
    $path = $Folder.Substring(0, 5)   # "disk:"
    foreach ($part in $Folder.Substring(6).Split('/')) {
        $path = "$path/$part"
        try { Invoke-RestMethod -Method Put -Uri "$api/resources?path=$([uri]::EscapeDataString($path))" -Headers $headers | Out-Null }
        catch { if ($_.Exception.Response.StatusCode.value__ -ne 409) { throw } }
    }

    $target = "$Folder/$name"
    $up = Invoke-RestMethod -Method Get -Uri "$api/resources/upload?path=$([uri]::EscapeDataString($target))&overwrite=true" -Headers $headers
    Invoke-RestMethod -Method Put -Uri $up.href -InFile $dump -ContentType "application/octet-stream" -TimeoutSec 1800 | Out-Null
    $meta = Invoke-RestMethod -Method Get -Uri "$api/resources?path=$([uri]::EscapeDataString($target))&fields=size,name" -Headers $headers
    if ([int64]$meta.size -ne $size) { throw "uploaded size $($meta.size) differs from local $size" }
    Log "uploaded $target ($($meta.size) bytes)"

    # keep the newest $Keep copies (names carry the timestamp)
    $list = Invoke-RestMethod -Method Get -Uri "$api/resources?path=$([uri]::EscapeDataString($Folder))&limit=1000&fields=_embedded.items.name,_embedded.items.type" -Headers $headers
    $names = @($list._embedded.items | Where-Object { $_.type -eq "file" -and $_.name -like "autoservice_*.dump" } | ForEach-Object { $_.name } | Sort-Object -Descending)
    if ($names.Count -gt $Keep) {
        foreach ($old in $names[$Keep..($names.Count - 1)]) {
            Invoke-RestMethod -Method Delete -Uri "$api/resources?path=$([uri]::EscapeDataString("$Folder/$old"))&permanently=true" -Headers $headers | Out-Null
            Log "deleted old copy $old"
        }
    }
    Log ("done, {0} copies on Yandex.Disk" -f [Math]::Min($names.Count, $Keep))
    Set-Content -Path (Join-Path $Root "last_ok.txt") -Value (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
}
catch {
    Log "ERROR: $($_.Exception.Message)"
    Set-Content -Path (Join-Path $Root "last_error.txt") -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $_.Exception.Message)
    exit 1
}
finally {
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    if ($dump -and (Test-Path $dump)) { Remove-Item $dump -Force -ErrorAction SilentlyContinue }
}
