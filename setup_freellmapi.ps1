$ErrorActionPreference = "Continue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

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
$lyraProgramsDir = Join-Path $env:LOCALAPPDATA "Programs\LYRA"
$possibleExes = @(
    "$scriptDir\freellmapi-desktop\FreeLLMAPI.exe",
    "$lyraProgramsDir\freellmapi-desktop\FreeLLMAPI.exe",
    "$env:LOCALAPPDATA\Programs\freellmapi\FreeLLMAPI.exe",
    "$env:LOCALAPPDATA\Programs\FreeLLMAPI\FreeLLMAPI.exe",
    "$env:ProgramFiles\FreeLLMAPI\FreeLLMAPI.exe"
)

$foundExe = $null
foreach ($p in $possibleExes) {
    if ($p -and (Test-Path $p)) {
        $foundExe = $p
        break
    }
}

if (-not $foundExe) {
    $bundled = Get-ChildItem "$scriptDir\freellmapi-desktop" -Filter "FreeLLMAPI.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($bundled) { $foundExe = $bundled.FullName }
}

# Auto-download portable FreeLLMAPI Windows ZIP on fresh user PCs when absent
if (-not $foundExe -and -not $env:LYRA_SKIP_GATEWAY_DOWNLOAD) {
    try {
        Write-Host "[*] Fetching latest FreeLLMAPI portable release from GitHub..." -ForegroundColor Cyan
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/tashfeenahmed/freellmapi/releases/latest" -TimeoutSec 15
        $winAsset = $rel.assets | Where-Object { $_.name -match "-win\.zip$" } | Select-Object -First 1
        if ($winAsset) {
            $destDir = Join-Path $lyraProgramsDir "freellmapi-desktop"
            New-Item -ItemType Directory -Force -Path $destDir | Out-Null
            $zipPath = Join-Path $env:TEMP "freellmapi-win.zip"
            Write-Host "[*] Downloading $($winAsset.name) ($([math]::Round($winAsset.size / 1MB, 1)) MB)..." -ForegroundColor Cyan
            Invoke-WebRequest -Uri $winAsset.browser_download_url -OutFile $zipPath -UseBasicParsing
            Expand-Archive -Path $zipPath -DestinationPath $destDir -Force
            Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
            $exeHit = Get-ChildItem -Path $destDir -Filter "FreeLLMAPI.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($exeHit) {
                $foundExe = $exeHit.FullName
                Write-Host "[OK] FreeLLMAPI installed to $destDir" -ForegroundColor Green
            }
        }
    } catch {
        Write-Host "[!] Auto-download skipped: $($_.Exception.Message)" -ForegroundColor Yellow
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
    Write-Host "[!] FreeLLMAPI Desktop could not be auto-installed. Visit https://github.com/tashfeenahmed/freellmapi/releases" -ForegroundColor Yellow
}
