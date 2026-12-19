# ESP database restore from a backup made by Backup-Database.ps1.
# ASCII only on purpose. Restores into an EMPTY database (it is NOT dropped or cleaned here).
#
#   powershell -ExecutionPolicy Bypass -File Restore-Database.ps1 -Dump C:\path\autoservice_20261219_0300.dump `
#       -DbHost 127.0.0.1 -DbPort 5432 -DbUser postgres -DbName autoservice_restored
#   (the password is asked from the PGPASSWORD environment variable: set it before, e.g. $env:PGPASSWORD = "...")
#
# Why not plain pg_restore: the Timeweb PostgreSQL writes ALTER COLUMN ... SET (pg_attver=...) after every
# table, an option that only exists on that provider; an ordinary PostgreSQL refuses it and the whole table is
# not created. The script removes these lines (they carry no data) and loads the rest with psql.

param(
    [Parameter(Mandatory = $true)][string]$Dump,
    [string]$Root = "C:\ESP-Backup",
    [string]$DbHost = "127.0.0.1",
    [int]$DbPort = 5432,
    [string]$DbUser = "postgres",
    [Parameter(Mandatory = $true)][string]$DbName
)

$ErrorActionPreference = "Stop"
$Bin = Join-Path $Root "pgsql\bin"
$sql = Join-Path $env:TEMP ("esp_restore_{0}.sql" -f ([guid]::NewGuid().ToString("N")))
try {
    & (Join-Path $Bin "pg_restore.exe") --no-owner --no-privileges -f $sql $Dump
    if ($LASTEXITCODE -ne 0) { throw "pg_restore could not read the dump" }
    $clean = $sql + ".clean"
    Get-Content $sql -Encoding UTF8 | Where-Object { $_ -notmatch 'SET \(pg_attver=' } | Set-Content $clean -Encoding UTF8
    & (Join-Path $Bin "psql.exe") -h $DbHost -p $DbPort -U $DbUser -d $DbName -v ON_ERROR_STOP=1 -q -f $clean
    if ($LASTEXITCODE -ne 0) { throw "psql failed while loading the dump" }
    Write-Host "Restored into $DbName. Check the row counts of the main tables, then point the app at it."
}
finally {
    Remove-Item $sql, ($sql + ".clean") -Force -ErrorAction SilentlyContinue
}
