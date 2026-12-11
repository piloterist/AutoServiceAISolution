# Install-KeepSessionTask.ps1 - run ONCE on OUR server, in PowerShell "as Administrator", under the same Windows
# user that is logged in there automatically (the one the node runs under).
#
# 1. Makes our own certificate for signing the .rdp file and tells Windows to trust it (no "unknown publisher" window).
# 2. Removes the old hourly / weekend / full-export tasks.
# 3. Creates ONE task "ESP Keep 5Systems Session": every hour at :50 it runs Keep-RemoteSession.ps1 (which opens and holds
#    the session only when no export session is alive on 5Systems).
# ASCII only.
#
#   cd C:\ESP-Export1C
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-KeepSessionTask.ps1
param(
    [string]$TaskName = 'ESP Keep 5Systems Session',
    [int]$Minute = 50,                                  # runs at hh:50 - ten minutes before the export on 5Systems
    [string]$Script = (Join-Path $PSScriptRoot 'Keep-RemoteSession.ps1')
)

$ErrorActionPreference = 'Stop'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw 'Run this in PowerShell "as Administrator".' }
if (-not (Test-Path $Script)) { throw "Not found: $Script" }

# 1. certificate + trust
$dir = Join-Path $env:APPDATA 'EspRemoteExport'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$thumbFile = Join-Path $dir 'rdp-cert-thumbprint.txt'
$cert = $null
if (Test-Path $thumbFile) {
    $thumb = (Get-Content $thumbFile -Raw).Trim()
    $cert = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Thumbprint -eq $thumb } | Select-Object -First 1
}
if (-not $cert) {
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=ESP RDP files' -CertStoreLocation Cert:\CurrentUser\My `
        -NotAfter (Get-Date).AddYears(10) -KeyExportPolicy NonExportable
    Set-Content -Path $thumbFile -Value $cert.Thumbprint -Encoding ASCII
    Write-Host "Certificate created: $($cert.Thumbprint)" -ForegroundColor Green
}
# trust it as a root (so the signature is valid) and as a trusted .rdp publisher (policy)
$tmp = Join-Path $env:TEMP 'esp-rdp.cer'
Export-Certificate -Cert $cert -FilePath $tmp | Out-Null
Import-Certificate -FilePath $tmp -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Import-Certificate -FilePath $tmp -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null
Remove-Item $tmp -Force
$policy = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services'
New-Item -Path $policy -Force | Out-Null
$existing = (Get-ItemProperty -Path $policy -Name TrustedCertThumbprints -ErrorAction SilentlyContinue).TrustedCertThumbprints
$list = @(); if ($existing) { $list = @($existing -split ',' | Where-Object { $_ }) }
if ($list -notcontains $cert.Thumbprint) { $list += $cert.Thumbprint }
Set-ItemProperty -Path $policy -Name TrustedCertThumbprints -Value ($list -join ',') -Type String
Write-Host 'Trusted .rdp publisher set.' -ForegroundColor Green

# 2. old tasks
foreach ($old in 'ESP Remote Export (hourly)', 'ESP Remote Export (weekend)', 'ESP Remote Export (full, daily 08)') {
    if (Get-ScheduledTask -TaskName $old -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $old -Confirm:$false
        Write-Host "Removed old task: $old"
    }
}

# 3. the keep-session task: every hour at hh:MM for a whole day, one instance at a time
$user = "$env:USERDOMAIN\$env:USERNAME"
$arg = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $Script
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg -WorkingDirectory (Split-Path $Script)
$start = '00:{0:00}' -f $Minute
$trigger = New-ScheduledTaskTrigger -Daily -At $start
$rep = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 10)
$trigger.Repetition = $rep.Repetition
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime | Format-List
Write-Host "Task created: $TaskName (every hour at :$('{0:00}' -f $Minute))." -ForegroundColor Green
Write-Host "Test now (connects even if packages are fresh):  powershell -NoProfile -ExecutionPolicy Bypass -File '$Script' -Force"
Write-Host "Log: $dir\keep-session.log"
