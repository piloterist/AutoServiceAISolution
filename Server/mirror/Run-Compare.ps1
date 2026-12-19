# ESP mirror - one comparison run (real database and files vs. the mirror; the real database is only READ).
# Started by the scheduled task "ESP Mirror Compare" every night, or by hand. ASCII only on purpose.
# Result: logs\compare-<date-time>.log (full text), compare_last.txt (one line: time + OK / DIFF / ERROR),
# compare_last_ok.txt (time of the last clean run). Logs older than 60 days are removed.

param(
    [string]$Root = "C:\ESP\mirror"
)

$logs = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
$log = Join-Path $logs "compare-$stamp.log"

Push-Location $Root
$ErrorActionPreference = "Continue"
$out = & docker.exe compose --env-file .env run --rm -T compare 2>&1 | Out-String
$code = $LASTEXITCODE
Pop-Location

[IO.File]::WriteAllText($log, $out, (New-Object System.Text.UTF8Encoding($true)))
$state = switch ($code) { 0 { "OK" } 1 { "DIFF" } default { "ERROR($code)" } }
$line = "{0}  {1}  {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm"), $state, $log
[IO.File]::WriteAllText((Join-Path $Root "compare_last.txt"), $line + "`r`n")
if ($code -eq 0) { [IO.File]::WriteAllText((Join-Path $Root "compare_last_ok.txt"), $line + "`r`n") }

Get-ChildItem $logs -Filter "compare-*.log" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-60) } | Remove-Item -Force -ErrorAction SilentlyContinue
exit $code
