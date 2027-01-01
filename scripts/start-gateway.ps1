#Requires -Version 5.1
param(
    [int]$Port = 7700,
    [switch]$NoBrowser,
    [switch]$Foreground,
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    & (Join-Path $PSScriptRoot "install-gateway.ps1")
}

$HealthUrl = "http://127.0.0.1:$Port/api/v1/health"
$AppUrl = "http://127.0.0.1:$Port"

function Get-ExpectedVersion {
    $cfgPath = Join-Path $RepoRoot "gateway\app\config.py"
    if (Test-Path $cfgPath) {
        $match = Select-String -Path $cfgPath -Pattern 'APP_VERSION\s*:\s*str\s*=\s*"([^"]+)"' | Select-Object -First 1
        if ($match) {
            return $match.Matches[0].Groups[1].Value
        }
    }
    return ""
}

function Get-GatewayHealth {
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 2
        if ($resp.status -eq "ok") { return $resp }
        return $null
    } catch {
        return $null
    }
}

function Stop-GatewayOnPort {
    param([int]$TargetPort)
    $stopped = $false
    try {
        $conns = Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
            foreach ($procId in $pids) {
                if ($procId -gt 0) {
                    Write-Host "[SIYAJ] Stopping previous gateway process (PID $procId) on port $TargetPort..." -ForegroundColor Yellow
                    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                    $stopped = $true
                }
            }
        }
    } catch {
        # Fallback below if Get-NetTCPConnection is unavailable
    }
    if (-not $stopped) {
        try {
            $pyProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
                $_.CommandLine -and $_.CommandLine -match "gateway\.app\.main:app"
            }
            foreach ($p in $pyProcs) {
                Write-Host "[SIYAJ] Stopping previous gateway process (PID $($p.ProcessId))..." -ForegroundColor Yellow
                Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
                $stopped = $true
            }
        } catch {
            # Ignore CIM errors
        }
    }
    for ($i = 0; $i -lt 20; $i++) {
        if ($null -eq (Get-GatewayHealth)) { break }
        Start-Sleep -Milliseconds 300
    }
}

$ExpectedVersion = Get-ExpectedVersion
$Health = Get-GatewayHealth

if ($null -ne $Health) {
    $RunningVersion = [string]$Health.version
    if ($Restart -or ($ExpectedVersion -and $RunningVersion -ne $ExpectedVersion)) {
        Write-Host "[SIYAJ] Replacing running gateway (v$RunningVersion) with local v$ExpectedVersion..." -ForegroundColor Cyan
        Stop-GatewayOnPort -TargetPort $Port
        $Health = $null
    }
}

if ($null -eq $Health) {
    Write-Host "[SIYAJ] Starting Control Plane Gateway v$ExpectedVersion on port $Port..." -ForegroundColor Cyan
    $env:SIYAJ_PORT = "$Port"
    if ($Foreground) {
        Set-Location $RepoRoot
        & $VenvPython -m uvicorn gateway.app.main:app --host 0.0.0.0 --port $Port
        exit $LASTEXITCODE
    }
    $LogOut = Join-Path $RepoRoot "gateway\data\gateway.out.log"
    $LogErr = Join-Path $RepoRoot "gateway\data\gateway.err.log"
    New-Item -ItemType Directory -Force -Path (Split-Path $LogOut) | Out-Null
    Start-Process -FilePath $VenvPython `
        -ArgumentList "-m", "uvicorn", "gateway.app.main:app", "--host", "0.0.0.0", "--port", "$Port" `
        -WorkingDirectory $RepoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $LogOut `
        -RedirectStandardError $LogErr

    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        $Health = Get-GatewayHealth
        if ($null -ne $Health) { $ready = $true; break }
    }
    if (-not $ready) {
        throw "SIYAJ Gateway did not become healthy on $HealthUrl. Check $LogErr"
    }
}

Write-Host "[SIYAJ] Gateway ONLINE (v$($Health.version)) -> $AppUrl" -ForegroundColor Green

if (-not $NoBrowser) {
    $browserPaths = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe"
    )
    $browser = $browserPaths | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($browser) {
        Start-Process -FilePath $browser -ArgumentList "--app=$AppUrl", "--window-size=1360,860"
    } else {
        Start-Process $AppUrl
    }
}
