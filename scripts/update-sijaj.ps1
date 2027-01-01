#Requires -Version 5.1
param(
    [string]$TargetDir = "",
    [int]$Port = 7700,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$DesktopDir = [Environment]::GetFolderPath("Desktop")

function Resolve-SiyajTargetDir {
    param([string]$Requested)
    if ($Requested -and $Requested.Trim() -ne "") {
        return $Requested.Trim()
    }

    # 1. If invoked from inside scripts\ folder, use its parent directory
    if ($PSScriptRoot) {
        $parent = Split-Path -Parent $PSScriptRoot
        if ($parent -and (Test-Path (Join-Path $parent "gateway\app\main.py"))) {
            return $parent
        }
    }

    # 2. Check existing Desktop shortcut target
    foreach ($lnkName in @("SIYAJ Enterprise AI.lnk", "SIYAJ.lnk")) {
        $lnkPath = Join-Path $DesktopDir $lnkName
        if (Test-Path $lnkPath) {
            try {
                $wsh = New-Object -ComObject WScript.Shell
                $sc = $wsh.CreateShortcut($lnkPath)
                if ($sc.WorkingDirectory -and (Test-Path (Join-Path $sc.WorkingDirectory "gateway\app\main.py"))) {
                    return $sc.WorkingDirectory
                }
            } catch {
                # Ignore shortcut parse error
            }
        }
    }

    # 3. Check common folders on Desktop & user profile
    $candidates = @(
        (Join-Path $DesktopDir "SIYAJ"),
        (Join-Path $DesktopDir "sijaj-enterprise-ai"),
        (Join-Path $env:USERPROFILE "SIYAJ"),
        (Join-Path $env:USERPROFILE "sijaj-enterprise-ai")
    )
    foreach ($c in $candidates) {
        if (Test-Path (Join-Path $c "gateway\app\main.py")) {
            return $c
        }
    }

    # 4. Default install path on Desktop
    return (Join-Path $DesktopDir "SIYAJ")
}

function Stop-RunningSiyaj {
    param([int]$TargetPort)
    try {
        $conns = Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
            foreach ($procId in $pids) {
                if ($procId -gt 0) {
                    Write-Host "[SIYAJ Update] Stopping running gateway (PID $procId) on port $TargetPort..." -ForegroundColor Yellow
                    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                }
            }
        }
    } catch {}
    try {
        $pyProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.CommandLine -and $_.CommandLine -match "gateway\.app\.main:app"
        }
        foreach ($p in $pyProcs) {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        }
    } catch {}
    Start-Sleep -Milliseconds 800
}

$InstallDir = Resolve-SiyajTargetDir -Requested $TargetDir
Write-Host "[SIYAJ Update] Target folder: $InstallDir" -ForegroundColor Cyan

# Ensure TLS 1.2 for Invoke-WebRequest on older PowerShell 5.1
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.ServicePointManager]::SecurityProtocol
} catch {}

$ZipUrl = "https://github.com/4p20/sijaj-enterprise-ai/releases/latest/download/SIYAJ-Windows.zip"
$TmpZip = Join-Path $env:TEMP ("sijaj_update_" + [Guid]::NewGuid().ToString("N") + ".zip")
$TmpExtract = Join-Path $env:TEMP ("sijaj_extract_" + [Guid]::NewGuid().ToString("N"))

try {
    Stop-RunningSiyaj -TargetPort $Port

    Write-Host "[SIYAJ Update] Downloading latest SIYAJ-Windows.zip from GitHub..." -ForegroundColor Cyan
    Invoke-WebRequest -Uri $ZipUrl -OutFile $TmpZip -UseBasicParsing

    Write-Host "[SIYAJ Update] Extracting package..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $TmpExtract | Out-Null
    Expand-Archive -Path $TmpZip -DestinationPath $TmpExtract -Force

    $SrcRoot = Join-Path $TmpExtract "SIYAJ"
    if (-not (Test-Path (Join-Path $SrcRoot "gateway\app\main.py"))) {
        throw "Downloaded archive does not contain SIYAJ\gateway\app\main.py."
    }

    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

    Write-Host "[SIYAJ Update] Updating app files (preserving gateway\data, .venv, models & keys)..." -ForegroundColor Cyan
    foreach ($folder in @("gateway", "worker", "scripts")) {
        $src = Join-Path $SrcRoot $folder
        $dst = Join-Path $InstallDir $folder
        if (Test-Path $src) {
            New-Item -ItemType Directory -Force -Path $dst | Out-Null
            robocopy $src $dst /E /XD data bin models uploads_tmp models_cache __pycache__ .pytest_cache /XF *.db *.db-wal *.db-shm .secret.key .jwt.key *.gguf *.log node_config.json /NFL /NDL /NJH /NJS /NC /NS | Out-Null
            if ($LASTEXITCODE -ge 8) { throw "robocopy failed for $folder (code $LASTEXITCODE)" }
        }
    }

    # Replace frontend\dist cleanly so old hashed JS bundles cannot linger
    $feSrc = Join-Path $SrcRoot "frontend\dist"
    $feDst = Join-Path $InstallDir "frontend\dist"
    if (Test-Path $feSrc) {
        New-Item -ItemType Directory -Force -Path $feDst | Out-Null
        robocopy $feSrc $feDst /MIR /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy failed for frontend\dist (code $LASTEXITCODE)" }
    }

    foreach ($topFile in @("Start-SIYAJ.bat", "Update-SIYAJ.bat", "README-START.txt")) {
        $fSrc = Join-Path $SrcRoot $topFile
        if (Test-Path $fSrc) {
            Copy-Item $fSrc (Join-Path $InstallDir $topFile) -Force
        }
    }

    # Refresh Desktop shortcut pointing to the updated folder
    $buildDesktop = Join-Path $InstallDir "scripts\build-desktop.ps1"
    if (Test-Path $buildDesktop) {
        & $buildDesktop
    }

    $cfgPath = Join-Path $InstallDir "gateway\app\config.py"
    $newVer = "latest"
    $m = Select-String -Path $cfgPath -Pattern 'APP_VERSION\s*:\s*str\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { $newVer = $m.Matches[0].Groups[1].Value }

    Write-Host "[SIYAJ Update] Updated successfully to v$newVer in $InstallDir" -ForegroundColor Green

    $startScript = Join-Path $InstallDir "scripts\start-gateway.ps1"
    if ($NoBrowser) {
        & $startScript -Port $Port -Restart -NoBrowser
    } else {
        & $startScript -Port $Port -Restart
    }
} finally {
    if (Test-Path $TmpZip) { Remove-Item $TmpZip -Force -ErrorAction SilentlyContinue }
    if (Test-Path $TmpExtract) { Remove-Item $TmpExtract -Recurse -Force -ErrorAction SilentlyContinue }
    $global:LASTEXITCODE = 0
}
