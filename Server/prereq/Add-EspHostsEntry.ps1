# Fallback for a client PC where http://esp.local does not open: pins the name to the server's IP.
# ASCII only. Run as Administrator on THAT client PC (not on the server).
param([string]$ServerIp = "192.168.0.102")
$hosts = "$env:SystemRoot\System32\drivers\etc\hosts"
$line = "$ServerIp esp.local"
if ((Get-Content $hosts) -contains $line) { Write-Host "Already there." -ForegroundColor Green; exit 0 }
Add-Content -Path $hosts -Value "`r`n$line"
Write-Host "Added: $line" -ForegroundColor Green
