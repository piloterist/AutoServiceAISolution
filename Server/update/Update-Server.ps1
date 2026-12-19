# ESP server update - builds the latest code of the repository (branch main) and restarts the mirror and the shadow on it.
# ASCII only on purpose. Run as Administrator (Update-Server.bat asks for it). Safe to run any time: if nothing changed
# it does nothing; if the new version does not start, it goes back to the previous one by itself.
# Not touched: the real (cloud) site, the camera node, the databases of the mirror (refreshed by itself) and the shadow
# (only the migration step runs on it, as a rehearsal of the cloud release).
# The repository is public: no password or token is needed.

param(
    [string]$MirrorRoot = "C:\ESP\mirror",
    [string]$ShadowRoot = "C:\ESP\shadow",
    [string]$Work = "C:\ESP\update",
    [string]$Repo = "piloterist/AutoServiceAISolution",
    [string]$Branch = "main",
    [string]$ApiUrl = "http://esp.local:8000",   # address of the mirror backend baked into the site image
    [string]$SourceDir = "",                      # test only: build from this folder instead of downloading
    [switch]$Force,
    [switch]$NoLock,                              # test only: do not restrict the rights of the .env files
    [switch]$NoMirror,
    [switch]$NoShadow
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $Work, (Join-Path $Work "logs"), (Join-Path $Work "src") | Out-Null
$LogFile = Join-Path $Work ("logs\update-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".log")
function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color; Add-Content -Path $LogFile -Value ("{0} {1}" -f (Get-Date -Format "HH:mm:ss"), $text) }
function Finish($state, $text) {
    $line = "{0}  {1}  {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm"), $state, $text
    [IO.File]::WriteAllText((Join-Path $Work "update_last.txt"), $line + "`r`n")
    if ($state -eq "OK") { [IO.File]::WriteAllText((Join-Path $Work "update_last_ok.txt"), $line + "`r`n") }
    Say $line $(if ($state -eq "OK") { "Green" } else { "Red" })
}
function Docker { & docker.exe @args; if ($LASTEXITCODE -ne 0) { throw "docker $($args -join ' ') failed (code $LASTEXITCODE)" } }

function Get-EnvValue($file, $key) {
    foreach ($l in Get-Content $file) { if ($l -match "^$key=(.*)$") { return $Matches[1].Trim() } }
    return $null
}
function Set-EnvValue($file, $key, $value) {
    $lines = @(Get-Content $file)
    $done = $false
    $out = foreach ($l in $lines) { if ($l -match "^$key=") { "$key=$value"; $done = $true } else { $l } }
    if (-not $done) { $out = @($out) + "$key=$value" }
    [IO.File]::WriteAllText($file, (($out -join "`n") + "`n"))
}
function Lock-Env($file) { if ($NoLock) { return }; & icacls $file /inheritance:r /grant:r "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" | Out-Null }
function Wait-Url($url, $seconds = 150) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try { $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 10; if ($r.StatusCode -eq 200) { return $true } } catch { }
        Start-Sleep -Seconds 5
    }
    return $false
}

try {
    & docker.exe info *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running. Start Docker Desktop and run again." }
    $mirrorOn = (-not $NoMirror) -and (Test-Path (Join-Path $MirrorRoot ".env"))
    $shadowOn = (-not $NoShadow) -and (Test-Path (Join-Path $ShadowRoot ".env"))
    if (-not $mirrorOn -and -not $shadowOn) { throw "Neither the mirror ($MirrorRoot) nor the shadow ($ShadowRoot) is installed." }

    # 1. which version
    if ($SourceDir) {
        $sha = "local" + (Get-Date -Format "MMddHHmmss"); $src = $SourceDir
        Say "Test mode: building from $SourceDir" Yellow
    } else {
        $sha = (Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/commits/$Branch" -Headers @{ "User-Agent" = "esp-update" }).sha
        $short = $sha.Substring(0, 7)
        $currentFile = Join-Path $Work "current.txt"
        $current = if (Test-Path $currentFile) { (Get-Content $currentFile -Raw).Trim() } else { "" }
        if ($current -eq $short -and -not $Force) { Finish "OK" "already up to date ($short), nothing to do"; exit 0 }
        $sha = $short
        $src = Join-Path $Work "src\$short"
        if (-not (Test-Path (Join-Path $src "backend\Dockerfile"))) {
            Say "Downloading version $short ..." Cyan
            $zip = Join-Path $Work "main-$short.zip"
            Invoke-WebRequest -Uri "https://github.com/$Repo/archive/$short.zip" -OutFile $zip -UseBasicParsing
            $tmp = Join-Path $Work "unpack"
            if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
            Expand-Archive -Path $zip -DestinationPath $tmp -Force
            $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
            if (Test-Path $src) { Remove-Item $src -Recurse -Force }
            Move-Item $inner.FullName $src
            Remove-Item $tmp, $zip -Recurse -Force
        }
    }

    # 2. build the images (the old ones stay: that is the way back)
    $backendImage = "esp-mirror-backend:$sha"; $frontendImage = "esp-mirror-frontend:$sha"
    Say "Building the backend image $backendImage (a few minutes) ..." Cyan
    Docker build -q -t $backendImage (Join-Path $src "backend")
    Say "Building the site image $frontendImage (several minutes the first time) ..." Cyan
    Docker build -q --build-arg "NEXT_PUBLIC_API_URL=$ApiUrl" -t $frontendImage (Join-Path $src "frontend")

    # the shadow must NEVER start on code without the shadow mode (it would run the real background jobs)
    $shadowCapable = $false
    & docker.exe run --rm $backendImage python -c "from app.core.config import Settings; assert 'shadow_mode' in Settings.model_fields" *> $null
    if ($LASTEXITCODE -eq 0) { $shadowCapable = $true }
    if ($shadowOn -and -not $shadowCapable) {
        Say "WARNING: this version has no shadow mode yet - the shadow is NOT updated (it stays on its current version)." Yellow
        $shadowOn = $false
    }

    # 3. switch the mirror, then the shadow; any failure goes back
    $done = @()
    $targets = @()
    if ($mirrorOn) { $targets += @{ Name = "mirror"; Root = $MirrorRoot; Health = "http://localhost:{0}/health"; Site = "http://localhost:{1}/login"; BackendPort = 8000; SitePort = 80; Shadow = $false } }
    if ($shadowOn) { $targets += @{ Name = "shadow"; Root = $ShadowRoot; Health = "http://localhost:{0}/health"; Site = "http://localhost:{1}/login"; BackendPort = 8100; SitePort = 8180; Shadow = $true } }
    foreach ($t in $targets) {
        $root = $t.Root; $envFile = Join-Path $root ".env"; $prevFile = Join-Path $root ".env.prev"
        Say ("Updating the " + $t.Name + " ...") Cyan
        Copy-Item $envFile $prevFile -Force; Lock-Env $prevFile
        Copy-Item (Join-Path $root "docker-compose.yml") (Join-Path $root "docker-compose.prev.yml") -Force
        $t.Applied = $true
        $done += $t
        # infrastructure files of the repository (compose, scripts) travel with the code
        $srcDir = Join-Path $src ("Server\" + $t.Name)
        foreach ($name in @("docker-compose.yml", "refresh.sh", "load.sh")) {
            $from = Join-Path $srcDir $name
            if (Test-Path $from) {
                Copy-Item $from (Join-Path $root $name) -Force
                if ($name.EndsWith(".sh")) { $p = Join-Path $root $name; [IO.File]::WriteAllText($p, ([IO.File]::ReadAllText($p) -replace "`r`n", "`n")) }
            }
        }
        Set-EnvValue $envFile "BACKEND_TAG" $sha
        Set-EnvValue $envFile "FRONTEND_TAG" $sha
        Lock-Env $envFile
        Push-Location $root
        try {
            if ($t.Shadow) {
                Say "Shadow: migration step on the copy of the data (rehearsal of the cloud release) ..." Cyan
                Docker compose --env-file .env up -d postgres
                Docker compose --env-file .env run --rm migrate
                Docker compose --env-file .env up -d backend frontend
            } else {
                Docker compose --env-file .env up -d
            }
        } finally { Pop-Location }
        $bp = Get-EnvValue $envFile "BACKEND_PORT"; if (-not $bp) { $bp = $t.BackendPort }
        $sp = Get-EnvValue $envFile "FRONTEND_PORT"; if (-not $sp) { $sp = $t.SitePort }
        $ok1 = Wait-Url ($t.Health -f $bp, $sp); $ok2 = Wait-Url ($t.Site -f $bp, $sp)
        if (-not ($ok1 -and $ok2)) { throw ("the " + $t.Name + " does not answer on the new version") }
        Say ("OK: the " + $t.Name + " runs on $sha.") Green
    }

    # 4. remember, tidy up
    if (-not $SourceDir) { Set-Content -Path (Join-Path $Work "current.txt") -Value $sha }
    Get-ChildItem (Join-Path $Work "src") -Directory | Sort-Object LastWriteTime -Descending | Select-Object -Skip 3 | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    $keep = @($sha) + @($done | ForEach-Object { Get-EnvValue (Join-Path $_.Root ".env.prev") "BACKEND_TAG" })
    foreach ($img in (& docker.exe images --format "{{.Repository}}:{{.Tag}}" | Where-Object { $_ -match "^esp-mirror-(backend|frontend):([0-9a-f]{7}|local\d{8,10})$" })) {
        $tag = $img.Split(":")[1]
        if ($keep -notcontains $tag) { & docker.exe rmi $img *> $null }
    }
    $names = ($done | ForEach-Object { $_.Name }) -join " + "
    Finish "OK" "updated to $sha ($names)"
    exit 0
} catch {
    $failure = $_.Exception.Message
    Say ("ERROR: " + $failure) Red
    # way back: previous tags and files, restart what was switched
    foreach ($t in @($done)) {
        $root = $t.Root
        if (Test-Path (Join-Path $root ".env.prev")) {
            Say ("Going back: the " + $t.Name + " to the previous version ...") Yellow
            Copy-Item (Join-Path $root ".env.prev") (Join-Path $root ".env") -Force; Lock-Env (Join-Path $root ".env")
            if (Test-Path (Join-Path $root "docker-compose.prev.yml")) { Copy-Item (Join-Path $root "docker-compose.prev.yml") (Join-Path $root "docker-compose.yml") -Force }
            Push-Location $root
            try {
                if ($t.Shadow) { & docker.exe compose --env-file .env up -d postgres backend frontend } else { & docker.exe compose --env-file .env up -d }
            } finally { Pop-Location }
        }
    }
    Finish "ERROR" $failure
    exit 1
}
