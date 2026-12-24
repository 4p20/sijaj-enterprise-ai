#Requires -Version 5.1
param(
    [int]$Port = 7700,
    [switch]$NoBrowser,
    [switch]$Foreground
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    & (Join-Path $PSScriptRoot "install-gateway.ps1")
}

$HealthUrl = "http://127.0.0.1:$Port/api/v1/health"
$AppUrl = "http://127.0.0.1:$Port"

function Test-GatewayUp {
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 2
        return ($resp.status -eq "ok")
    } catch {
        return $false
    }
}

if (-not (Test-GatewayUp)) {
    Write-Host "[SIYAJ] Starting Control Plane Gateway on port $Port..." -ForegroundColor Cyan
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
        if (Test-GatewayUp) { $ready = $true; break }
    }
    if (-not $ready) {
        throw "SIYAJ Gateway did not become healthy on $HealthUrl. Check $LogErr"
    }
}

Write-Host "[SIYAJ] Gateway ONLINE -> $AppUrl" -ForegroundColor Green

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
