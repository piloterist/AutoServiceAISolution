# ESP local server - step 1: prerequisites (WSL2, Docker Desktop, folders, firewall).
# ASCII only on purpose. Run as Administrator (Install.bat asks for it). Safe to run again after the reboot.
# It does NOT stop or change anything that is already running (the camera node keeps working).

param(
    [string]$EspRoot = "C:\ESP"
)

$ErrorActionPreference = "Stop"
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
$needReboot = $false

Say "=== ESP server prerequisites ===" Cyan

# --- 1. what we have --------------------------------------------------------------------------
$os = Get-CimInstance Win32_OperatingSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$ramGb = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
$cFree = [math]::Round((Get-PSDrive C).Free / 1GB, 0)
Say ("Windows: {0}, RAM: {1} GB, free on C: {2} GB" -f $os.Caption, $ramGb, $cFree)
if ($os.Caption -notmatch "Pro|Enterprise|Education|Server") {
    Say "WARNING: Windows Home may not run Docker Desktop with WSL2 well. Windows 11 Pro is expected." Yellow
}
if ($cpu.VirtualizationFirmwareEnabled -eq $false) {
    Say "ERROR: virtualization is OFF in BIOS/UEFI (Intel VT-x / AMD-V / SVM). Turn it on and run this again." Red
    exit 1
}
if ($ramGb -lt 8) { Say "WARNING: less than 8 GB RAM - the mirror will be slow." Yellow }
if ($cFree -lt 60) { Say "WARNING: less than 60 GB free on C:." Yellow }

# --- 2. WSL2 + Virtual Machine Platform ---------------------------------------------------------
foreach ($feature in @("Microsoft-Windows-Subsystem-Linux", "VirtualMachinePlatform")) {
    $state = (Get-WindowsOptionalFeature -Online -FeatureName $feature).State
    if ($state -ne "Enabled") {
        Say "Enabling Windows feature $feature ..." Cyan
        $out = & dism.exe /online /enable-feature /featurename:$feature /all /norestart
        if ($LASTEXITCODE -eq 3010) { $needReboot = $true }
        elseif ($LASTEXITCODE -ne 0) { Say "ERROR: dism failed for $feature (code $LASTEXITCODE)" Red; $out | Select-Object -Last 5; exit 1 }
    } else {
        Say "Windows feature $feature is already on." Green
    }
}
if ($needReboot) {
    # WSL itself can only be set up after the restart: stop here, do not touch wsl.exe yet.
    Say ""
    Say "RESTART THE PC NOW (WSL2 features were just turned on)." Yellow
    Say "After the restart run Install.bat again - it will continue with Docker Desktop." Yellow
    exit 0
}

# WSL2 kernel and default version. Native tools write to stderr, so errors are not fatal here.
$prev = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & wsl.exe --update 2>&1 | Out-Null
    & wsl.exe --set-default-version 2 2>&1 | Out-Null
} catch { }
$ErrorActionPreference = $prev

# --- 3. Docker Desktop --------------------------------------------------------------------------
$dockerExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
if (Test-Path $dockerExe) {
    Say "Docker Desktop is already installed." Green
} else {
    Say "Installing Docker Desktop (about 600 MB, a few minutes) ..." Cyan
    $installed = $false
    if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
        & winget.exe install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements --silent
        $installed = Test-Path $dockerExe
    }
    if (-not $installed) {
        Say "winget did not work, downloading the installer directly ..." Yellow
        $installer = Join-Path $env:TEMP "DockerDesktopInstaller.exe"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri "https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe" -OutFile $installer -UseBasicParsing
        Start-Process -FilePath $installer -ArgumentList "install", "--quiet", "--accept-license", "--backend=wsl-2" -Wait
        $installed = Test-Path $dockerExe
    }
    if (-not $installed) { Say "ERROR: Docker Desktop was not installed. Send this window to the developer." Red; exit 1 }
    Say "Docker Desktop installed." Green
    $needReboot = $true
}

# --- 4. folders ---------------------------------------------------------------------------------
foreach ($dir in @("storage\Bays", "storage\Calls", "storage\Leads", "mirror", "logs", "backups")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $EspRoot $dir) | Out-Null
}
Say "Folders created under $EspRoot (storage = files, mirror = local site, logs, backups)." Green

# --- 5. firewall: the local site on port 80, only from the local network -----------------------
$rule = "ESP local site (HTTP 80, LAN only)"
if (-not (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort 80 -Action Allow -RemoteAddress LocalSubnet -Profile Any | Out-Null
    Say "Firewall rule added: TCP 80 from the local subnet only." Green
} else {
    Say "Firewall rule for port 80 already exists." Green
}

# --- 6. power: the server must never sleep ------------------------------------------------------
& powercfg.exe /change standby-timeout-ac 0 | Out-Null
& powercfg.exe /change hibernate-timeout-ac 0 | Out-Null
Say "Sleep and hibernate are off (on AC power)." Green

# --- 7. result ----------------------------------------------------------------------------------
Say ""
if ($needReboot) {
    Say "RESTART THE PC NOW (Docker Desktop and WSL2 need it). After the restart: sign in, wait until the Docker" Yellow
    Say "whale icon in the tray stops animating (accept the Docker agreement if it asks), then run Install.bat again" Yellow
    Say "- it will print the final check." Yellow
} else {
    $dockerOk = $false
    $ErrorActionPreference = "Continue"
    try { & docker.exe info *> $null; $dockerOk = ($LASTEXITCODE -eq 0) } catch { }
    if ($dockerOk) {
        Say "OK: Docker works. Version: $(& docker.exe --version)" Green
        Say "Prerequisites are ready. Tell the developer." Green
    } else {
        Say "Docker is installed but not running yet. Start 'Docker Desktop' from the Start menu, wait for the whale" Yellow
        Say "icon to settle, then run Install.bat once more." Yellow
    }
}
