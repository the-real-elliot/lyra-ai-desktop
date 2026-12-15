$ErrorActionPreference = "Continue"

Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "  FreeLLMAPI Local Gateway Setup & Launcher  " -ForegroundColor Cyan
Write-Host "=============================================" -ForegroundColor Cyan
Write-Host ""

$urls = @("http://127.0.0.1:31415/v1/models", "http://localhost:3001/v1/models")

function Test-Gateway {
    foreach ($u in $urls) {
        try {
            $resp = Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200 -or $resp.StatusCode -eq 401) {
                return $u
            }
        } catch {
            if ($_.Exception.Response -and $_.Exception.Response.StatusCode) {
                return $u
            }
        }
    }
    return $null
}

$runningUrl = Test-Gateway
if ($runningUrl) {
    Write-Host "[OK] FreeLLMAPI is already running at $runningUrl" -ForegroundColor Green
    exit 0
}

Write-Host "[*] FreeLLMAPI is not running yet. Checking local installation..." -ForegroundColor Yellow

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$possibleExes = @(
    "$scriptDir\freellmapi-desktop\FreeLLMAPI.exe",
    "$env:LOCALAPPDATA\Programs\freellmapi\FreeLLMAPI.exe",
    "$env:LOCALAPPDATA\Programs\FreeLLMAPI\FreeLLMAPI.exe",
    "$env:ProgramFiles\FreeLLMAPI\FreeLLMAPI.exe"
)

$foundExe = $null
foreach ($p in $possibleExes) {
    if (Test-Path $p) {
        $foundExe = $p
        break
    }
}

if (-not $foundExe) {
    $bundled = Get-ChildItem "$scriptDir\freellmapi-desktop" -Filter "FreeLLMAPI.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($bundled) {
        $foundExe = $bundled.FullName
    }
}

if ($foundExe) {
    Write-Host "[*] Launching FreeLLMAPI Desktop from $foundExe..." -ForegroundColor Cyan
    Start-Process -FilePath $foundExe
    for ($i = 0; $i -lt 15; $i++) {
        Start-Sleep -Seconds 1
        $runningUrl = Test-Gateway
        if ($runningUrl) {
            Write-Host "[OK] FreeLLMAPI is online at $runningUrl" -ForegroundColor Green
            exit 0
        }
    }
    Write-Host "[*] FreeLLMAPI started; give it a moment to finish initializing." -ForegroundColor Yellow
} else {
    Write-Host "[!] Local FreeLLMAPI.exe not found. Opening GitHub Releases..." -ForegroundColor Yellow
    Start-Process "https://github.com/tashfeenahmed/freellmapi/releases"
}
