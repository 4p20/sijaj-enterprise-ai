#Requires -Version 5.1
param(
    [switch]$SkipFrontendBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

if (-not $SkipFrontendBuild) {
    Push-Location (Join-Path $RepoRoot "frontend")
    try {
        Write-Host "[SIYAJ Package] Building latest frontend/dist..." -ForegroundColor Cyan
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
    } finally {
        Pop-Location
    }
}

$DistIndex = Join-Path $RepoRoot "frontend\dist\index.html"
if (-not (Test-Path $DistIndex)) {
    throw "frontend/dist/index.html missing. Build frontend first."
}

$OutDir = Join-Path $RepoRoot "dist"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$ZipPath = Join-Path $OutDir "SIYAJ-Windows.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }

$StageDir = Join-Path $env:TEMP ("sijaj_pkg_" + [Guid]::NewGuid().ToString("N"))
$AppRoot = Join-Path $StageDir "SIYAJ"
New-Item -ItemType Directory -Force -Path $AppRoot | Out-Null

try {
    foreach ($folder in @("gateway", "worker", "scripts")) {
        $src = Join-Path $RepoRoot $folder
        $dst = Join-Path $AppRoot $folder
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
        robocopy $src $dst /E /XD __pycache__ data bin models uploads_tmp models_cache .pytest_cache /XF *.pyc *.db *.db-wal *.db-shm *.gguf *.log node_config.json .secret.key .jwt.key /NFL /NDL /NJH /NJS /NC /NS | Out-Null
    }

    $feDst = Join-Path $AppRoot "frontend\dist"
    New-Item -ItemType Directory -Force -Path $feDst | Out-Null
    robocopy (Join-Path $RepoRoot "frontend\dist") $feDst /E /NFL /NDL /NJH /NJS /NC /NS | Out-Null

    $startBat = @"
@echo off
title SIYAJ - Enterprise Local AI Desktop
cd /d %~dp0
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-gateway.ps1"
"@
    Set-Content -Path (Join-Path $AppRoot "Start-SIYAJ.bat") -Value $startBat -Encoding ASCII

    $updateBat = @"
@echo off
title SIYAJ - Update to Latest Release
cd /d %~dp0
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\update-sijaj.ps1"
pause
"@
    Set-Content -Path (Join-Path $AppRoot "Update-SIYAJ.bat") -Value $updateBat -Encoding ASCII

    $readmeTxt = @"
SIYAJ v2.0.0 (سياج) — Standalone Desktop App (Windows 10/11)
=============================================================

1. Extract this folder anywhere (for example Desktop\SIYAJ).
2. Double-click Start-SIYAJ.bat (auto-installs Python if needed, creates Desktop shortcut, launches SIYAJ v2.0.0).
3. Double-click Update-SIYAJ.bat anytime to pull the latest release from GitHub while preserving gateway\data and .venv.
4. Open War Room, Red-Flag Radar, or Audit Replay from the sidebar.
"@
    Set-Content -Path (Join-Path $AppRoot "README-START.txt") -Value $readmeTxt -Encoding UTF8

    Compress-Archive -Path $AppRoot -DestinationPath $ZipPath -CompressionLevel Optimal
    $sizeMb = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
    Write-Host "[SIYAJ Package] Created $ZipPath ($sizeMb MB)" -ForegroundColor Green
} finally {
    Remove-Item $StageDir -Recurse -Force -ErrorAction SilentlyContinue
}
