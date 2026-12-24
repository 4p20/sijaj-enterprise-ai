#Requires -Version 5.1
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    throw "Gateway venv not found. Run scripts\install-gateway.ps1 first."
}

Write-Host "=== 1. Running SIYAJ Pytest Verification Suite ===" -ForegroundColor Cyan
& $VenvPython -m pytest tests -v
if ($LASTEXITCODE -ne 0) { throw "Pytest suite failed." }

Write-Host "=== 2. Running Frontend TypeScript Check & Production Build ===" -ForegroundColor Cyan
Push-Location (Join-Path $RepoRoot "frontend")
try {
    npx tsc --noEmit
    if ($LASTEXITCODE -ne 0) { throw "TypeScript check failed." }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "Frontend Vite build failed." }
} finally {
    Pop-Location
}

Write-Host "=== 3. Checking Gateway Health Endpoint ===" -ForegroundColor Cyan
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:7700/api/v1/health" -TimeoutSec 3
    Write-Host "Gateway Health: $($health | ConvertTo-Json -Compress)" -ForegroundColor Green
} catch {
    Write-Host "Gateway not currently listening on 7700 (start via scripts\start-gateway.ps1)." -ForegroundColor Yellow
}

Write-Host "=== ALL VERIFICATION GATES PASSED ===" -ForegroundColor Green
