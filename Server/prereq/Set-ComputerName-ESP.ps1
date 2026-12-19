# Renames this PC to ESP so that http://esp.local opens it on every Windows PC of the network (mDNS).
# ASCII only. Run as Administrator, then RESTART. Safe: keeps Windows auto-logon working.
#
# AFTER the restart the RDP login name changes: use  ESP\<your user>  or  .\<your user>  (not the old PC name).
# The camera node, Docker and everything else keep working; only the PC name changes.

$ErrorActionPreference = "Stop"
$new = "ESP"
$old = $env:COMPUTERNAME
if ($old -ieq $new) { Write-Host "The PC is already named $new." -ForegroundColor Green; exit 0 }

Rename-Computer -NewName $new -Force

# auto-logon stores the PC name as the "domain" of the local account: keep it in step with the new name
$winlogon = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon"
$domain = (Get-ItemProperty $winlogon -Name DefaultDomainName -ErrorAction SilentlyContinue).DefaultDomainName
if ($domain -and ($domain -ieq $old)) {
    Set-ItemProperty $winlogon -Name DefaultDomainName -Value $new
    Write-Host "Auto-logon domain changed $old -> $new" -ForegroundColor Green
}
Write-Host "Renamed $old -> $new. RESTART the PC to apply (Restart-Computer)." -ForegroundColor Yellow
Write-Host "After it: http://esp.local (and RDP as ESP\<user>)." -ForegroundColor Yellow
