param([switch]$SkipGateway)
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $Root "data"
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "workspace") | Out-Null

# Ensure local config files exist from clean templates for this user's PC
foreach ($pair in @(
    @("settings.example.json", "settings.json"),
    @("voice_config.example.json", "voice_config.json")
)) {
    $src = Join-Path $DataDir $pair[0]
    $dst = Join-Path $DataDir $pair[1]
    if ((Test-Path $src) -and (-not (Test-Path $dst))) {
        Copy-Item $src $dst -Force
    }
}

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$VenvPyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
$ReadyMarker = Join-Path $Root ".venv\.lyra_deps_ok"

if ((Test-Path $VenvPy) -and (Test-Path $VenvPyw)) {
    if (Test-Path $ReadyMarker) { exit 0 }
    & $VenvPy -c "import fastapi, uvicorn, webview, playwright, edge_tts" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Set-Content -Path $ReadyMarker -Value "ok" -Encoding ASCII
        exit 0
    }
}

function Find-SystemPython {
    foreach ($cmd in @("py", "python", "python3")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found) {
            try {
                $ver = if ($cmd -eq "py") { & py -3 -c "import sys; print(sys.version_info[:2])" 2>$null } else { & $cmd -c "import sys; print(sys.version_info[:2])" 2>$null }
                if ($ver -match "\(3,\s*(1[1-9]|[2-9]\d)\)") { return $cmd }
            } catch {}
        }
    }
    return $null
}

$PyCmd = Find-SystemPython
if (-not $PyCmd) {
    $Winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($Winget) {
        Write-Host "[*] Installing Python 3.11 for LYRA (first-time setup)..." -ForegroundColor Cyan
        & winget install -e --id Python.Python.3.11 --silent --accept-package-agreements --accept-source-agreements
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
        $PyCmd = Find-SystemPython
    }
}

if (-not $PyCmd) {
    Write-Host "[ERR] Python 3.11+ was not found on this PC." -ForegroundColor Red
    Write-Host "      Recommended: Download 1-click LYRA_Setup.exe from GitHub Releases (no Python needed):" -ForegroundColor Yellow
    Write-Host "      https://github.com/the-real-elliot/lyra-ai-desktop/releases/latest" -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path $VenvPy)) {
    Write-Host "[1/3] Creating virtual environment in $Root\.venv ..." -ForegroundColor Cyan
    if ($PyCmd -eq "py") { & py -3 -m venv (Join-Path $Root ".venv") } else { & $PyCmd -m venv (Join-Path $Root ".venv") }
}

Write-Host "[2/3] Installing Python packages (first run only)..." -ForegroundColor Cyan
& $VenvPy -m pip install --upgrade pip --quiet
& $VenvPy -m pip install -r (Join-Path $Root "requirements.txt") --quiet
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERR] pip install failed. Check internet connection and retry." -ForegroundColor Red
    exit 1
}

Write-Host "[3/3] Checking Playwright Chromium inspector..." -ForegroundColor Cyan
try { & $VenvPy -m playwright install chromium | Out-Null } catch {}

Set-Content -Path $ReadyMarker -Value "ok" -Encoding ASCII

if (-not $SkipGateway) {
    $GwScript = Join-Path $Root "setup_freellmapi.ps1"
    if (Test-Path $GwScript) {
        powershell -NoProfile -ExecutionPolicy Bypass -File $GwScript
    }
}

Write-Host "[OK] LYRA environment ready for this PC." -ForegroundColor Green
exit 0
