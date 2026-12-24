#Requires -Version 5.1
param(
    [string]$GatewayUrl = "__DEFAULT_GATEWAY_URL__",
    [string]$PairCode = "__DEFAULT_PAIR_CODE__",
    [string]$DisplayName = "",
    [int]$WorkerPort = 7701,
    [switch]$SkipBinaryDownload
)

$ErrorActionPreference = "Stop"

# Handle direct execution from repo scripts/ vs extracted worker zip root
if (Test-Path (Join-Path $PSScriptRoot "worker\agent.py")) {
    $WorkRoot = $PSScriptRoot
} elseif (Test-Path (Join-Path (Split-Path -Parent $PSScriptRoot) "worker\agent.py")) {
    $WorkRoot = Split-Path -Parent $PSScriptRoot
} else {
    $WorkRoot = $PSScriptRoot
}
Set-Location $WorkRoot

if ([string]::IsNullOrWhiteSpace($GatewayUrl) -or $GatewayUrl -eq "__DEFAULT_GATEWAY_URL__") {
    $GatewayUrl = Read-Host "Enter SIYAJ Gateway URL (e.g. http://192.168.1.10:7700)"
}
$GatewayUrl = $GatewayUrl.TrimEnd("/")

if ($PairCode -eq "__DEFAULT_PAIR_CODE__") {
    $PairCode = ""
}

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
    Write-Host "[SIYAJ Worker] Installing Python 3.12 via winget..." -ForegroundColor Yellow
    winget install --id Python.Python.3.12 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
    $installed = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    if (Test-Path $installed) { return $installed }
    throw "Python 3.12 installation failed. Please install Python 3.12 manually."
}

function Detect-GpuBackend {
    if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
        return "cuda"
    }
    try {
        $gpus = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
        foreach ($g in $gpus) {
            if ($g.Name -match "NVIDIA") { return "cuda" }
            if ($g.Name -match "AMD|Radeon|Intel.*Arc|Iris") { return "vulkan" }
        }
    } catch {}
    return "cpu"
}

function Ensure-LlamaServerBinary([string]$Backend) {
    $BinDir = Join-Path $WorkRoot "worker\bin"
    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
    $ExePath = Join-Path $BinDir "llama-server.exe"
    if (Test-Path $ExePath) {
        Write-Host "[SIYAJ Worker] llama-server.exe already present." -ForegroundColor Green
        return
    }
    Write-Host "[SIYAJ Worker] Downloading Windows llama-server ($Backend) from ggml-org/llama.cpp..." -ForegroundColor Cyan
    try {
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers @{ "User-Agent" = "SIYAJ-Worker" } -TimeoutSec 20
        $pattern = switch ($Backend) {
            "cuda"   { "bin-win-cuda-12.*-x64\.zip$" }
            "vulkan" { "bin-win-vulkan-x64\.zip$" }
            default  { "bin-win-cpu-x64\.zip$" }
        }
        $asset = $rel.assets | Where-Object { $_.name -match $pattern } | Select-Object -First 1
        if (-not $asset) {
            $asset = $rel.assets | Where-Object { $_.name -match "bin-win-cpu-x64\.zip$" } | Select-Object -First 1
        }
        if ($asset) {
            $zipPath = Join-Path $env:TEMP "sijaj-llama-bin.zip"
            Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zipPath -UseBasicParsing
            Expand-Archive -Path $zipPath -DestinationPath $BinDir -Force
            Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
            Write-Host "[SIYAJ Worker] Downloaded $($asset.name)" -ForegroundColor Green
        }
    } catch {
        Write-Host "[SIYAJ Worker] Warning: Could not auto-download llama-server.exe: $_" -ForegroundColor Yellow
    }
}

$PythonExe = Resolve-PythonExe
$VenvDir = Join-Path $WorkRoot ".venv-worker"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[SIYAJ Worker] Creating worker Python environment..."
    & $PythonExe -m venv $VenvDir
}

Write-Host "[SIYAJ Worker] Installing worker dependencies..."
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPython -m pip install -r (Join-Path $WorkRoot "worker\requirements.txt") --quiet

if (-not $SkipBinaryDownload) {
    $backend = Detect-GpuBackend
    Ensure-LlamaServerBinary -Backend $backend
}

$ConfigFile = Join-Path $WorkRoot "worker\node_config.json"
if (-not (Test-Path $ConfigFile)) {
    if ([string]::IsNullOrWhiteSpace($PairCode)) {
        $PairCode = Read-Host "Enter the 6-digit Pairing Code from SIYAJ Admin -> Fleet -> + Add Laptop"
    }
    Write-Host "[SIYAJ Worker] Pairing with Gateway $GatewayUrl ..." -ForegroundColor Cyan
    $pairArgs = @("-m", "worker.agent", "--pair", "--gateway", $GatewayUrl, "--code", $PairCode.Trim(), "--port", "$WorkerPort")
    if (-not [string]::IsNullOrWhiteSpace($DisplayName)) {
        $pairArgs += @("--name", $DisplayName)
    }
    & $VenvPython @pairArgs
    if ($LASTEXITCODE -ne 0) { throw "Pairing failed. Verify the 6-digit code and Gateway URL." }
}

Write-Host "[SIYAJ Worker] Connected! Starting encrypted LAN Worker Agent on port $WorkerPort..." -ForegroundColor Green
& $VenvPython -m worker.agent
