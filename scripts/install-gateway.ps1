#Requires -Version 5.1
param(
    [switch]$SkipFrontend,
    [switch]$SkipFirewall
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

function Resolve-PythonExe {
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "C:\Python312\python.exe",
        "C:\Python311\python.exe"
    )
    foreach ($p in $candidates) {
        if (Test-Path $p) { return $p }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch "WindowsApps") {
        return $cmd.Source
    }
    throw "Python 3.11+ not found. Install Python 3.12 via winget install Python.Python.3.12 --scope user"
}

Write-Host "[SIYAJ] Installing Control Plane Gateway in $RepoRoot" -ForegroundColor Cyan
$PythonExe = Resolve-PythonExe
Write-Host "[SIYAJ] Using Python: $PythonExe"

$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[SIYAJ] Creating virtual environment..."
    & $PythonExe -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python venv." }
}

Write-Host "[SIYAJ] Installing Gateway Python dependencies..."
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPython -m pip install -r (Join-Path $RepoRoot "gateway\requirements.txt") --quiet
if ($LASTEXITCODE -ne 0) { throw "Failed to install gateway requirements." }

if (-not $SkipFrontend) {
    $FrontendDir = Join-Path $RepoRoot "frontend"
    $DistIndex = Join-Path $FrontendDir "dist\index.html"
    $NodeCmd = Get-Command npm -ErrorAction SilentlyContinue
    if ($NodeCmd -and (Test-Path (Join-Path $FrontendDir "package.json"))) {
        Write-Host "[SIYAJ] Building React/Vite Frontend..."
        Push-Location $FrontendDir
        try {
            if (-not (Test-Path "node_modules")) {
                npm install --no-audit --no-fund
                if ($LASTEXITCODE -ne 0) { throw "npm install failed." }
            }
            npm run build
            if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
        } finally {
            Pop-Location
        }
    } elseif (Test-Path $DistIndex) {
        Write-Host "[SIYAJ] Pre-built frontend/dist detected (Node.js not required)." -ForegroundColor Green
    } else {
        Write-Host "[SIYAJ] Warning: Node.js/npm missing and frontend/dist not found." -ForegroundColor Yellow
    }
}

if (-not $SkipFirewall) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator
    )
    if ($isAdmin) {
        $rule = Get-NetFirewallRule -DisplayName "SIYAJ Gateway TCP 7700" -ErrorAction SilentlyContinue
        if (-not $rule) {
            New-NetFirewallRule -DisplayName "SIYAJ Gateway TCP 7700" -Direction Inbound -Protocol TCP -LocalPort 7700 -Action Allow | Out-Null
            Write-Host "[SIYAJ] Windows Firewall rule added for TCP 7700." -ForegroundColor Green
        }
    } else {
        Write-Host "[SIYAJ] Note: Run as Administrator once if LAN laptops cannot reach TCP 7700." -ForegroundColor Yellow
    }
}

Write-Host "[SIYAJ] Installation complete." -ForegroundColor Green
