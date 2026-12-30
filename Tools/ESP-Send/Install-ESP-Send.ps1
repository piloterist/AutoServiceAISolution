# ESP Send - one-time install for the current Windows user (no administrator rights needed).
# Registers the espsend:// link: the "Telegram" button in ESP downloads the chosen videos, puts them
# on the clipboard and opens the Telegram chat with the client - you only press Ctrl+V and Enter.
param(
    [string[]]$Hosts = @(
        'piloterist-autoserviceaisolution-8706.twc1.net',
        'in.autoserviceaisolution.ru',
        'esp.local',
        'localhost',
        '127.0.0.1'
    )
)
$ErrorActionPreference = 'Stop'
$source = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = Join-Path $env:LOCALAPPDATA 'ESP-Send'
New-Item -ItemType Directory -Force -Path $target | Out-Null
foreach ($name in 'espsend.ps1', 'espsend.vbs') {
    Copy-Item -Force -Path (Join-Path $source $name) -Destination (Join-Path $target $name)
    Unblock-File -Path (Join-Path $target $name)
}
Set-Content -Path (Join-Path $target 'hosts.txt') -Value $Hosts -Encoding ASCII

$key = 'HKCU:\Software\Classes\espsend'
New-Item -Force -Path $key | Out-Null
Set-ItemProperty -Path $key -Name '(default)' -Value 'URL:ESP Send'
Set-ItemProperty -Path $key -Name 'URL Protocol' -Value ''
New-Item -Force -Path "$key\shell\open\command" | Out-Null
$command = 'wscript.exe //B "' + (Join-Path $target 'espsend.vbs') + '" "%1"'
Set-ItemProperty -Path "$key\shell\open\command" -Name '(default)' -Value $command

Write-Host 'ESP Send installed.'
Write-Host ('Folder: ' + $target)
Write-Host 'Allowed servers: ' ($Hosts -join ', ')
Write-Host 'Now in ESP: Video of the mechanic -> tick videos -> Telegram. The first time the browser asks to open ESP Send: allow it (tick "always").'
