param([switch]$FromSource, [string]$TargetDir = "")
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

Write-Host "===============================================" -ForegroundColor Cyan
Write-Host "  LYRA Desktop AI OS - Installer & Updater" -ForegroundColor Cyan
Write-Host "===============================================" -ForegroundColor Cyan

$Repo = "https://github.com/the-real-elliot/lyra-ai-desktop"
$ReleaseExeUrl = "$Repo/releases/latest/download/LYRA_Setup.exe"
$RepoZipUrl = "$Repo/archive/refs/heads/main.zip"
$BatUrl = "$Repo/raw/main/Install_LYRA_AI.bat"

# Detect if user ran inside an existing cloned repo folder and update files directly
$CwdHasApp = (Test-Path (Join-Path (Get-Location).Path "app\server.py")) -and (Test-Path (Join-Path (Get-Location).Path "requirements.txt"))
if ($FromSource -or $CwdHasApp -or $TargetDir) {
    $Dest = if ($TargetDir) { $TargetDir } elseif ($CwdHasApp) { (Get-Location).Path } else { Join-Path $env:LOCALAPPDATA "Programs\LYRA\app" }
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    Write-Host "[1/3] Updating source files in $Dest from GitHub main..." -ForegroundColor Cyan
    $ZipTmp = Join-Path $env:TEMP "lyra_main_update.zip"
    $ExtTmp = Join-Path $env:TEMP "lyra_main_extract"
    if (Test-Path $ExtTmp) { Remove-Item $ExtTmp -Recurse -Force }
    Invoke-WebRequest -Uri $RepoZipUrl -OutFile $ZipTmp -UseBasicParsing
    Expand-Archive -Path $ZipTmp -DestinationPath $ExtTmp -Force
    Remove-Item $ZipTmp -Force -ErrorAction SilentlyContinue
    $Inner = Get-ChildItem -Path $ExtTmp -Directory | Select-Object -First 1
    Get-ChildItem -Path $Inner.FullName | ForEach-Object {
        if ($_.Name -notin @("data", ".env", ".venv", "workspace")) {
            Copy-Item -Path $_.FullName -Destination (Join-Path $Dest $_.Name) -Recurse -Force
        }
    }
    $SetupScript = Join-Path $Dest "setup_env.ps1"
    if (Test-Path $SetupScript) {
        powershell -NoProfile -ExecutionPolicy Bypass -File $SetupScript -SkipGateway
    }
    Remove-Item $ExtTmp -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "[OK] Updated $Dest safely (preserved local settings, database & workspace)." -ForegroundColor Green
    exit 0
}

$SetupTmp = Join-Path $env:TEMP "LYRA_Setup.exe"
try {
    Write-Host "[1/2] Downloading latest LYRA_Setup.exe for your Windows profile..." -ForegroundColor Cyan
    Invoke-WebRequest -Uri $ReleaseExeUrl -OutFile $SetupTmp -UseBasicParsing
    Write-Host "[2/2] Running LYRA_Setup.exe (installs/updates $env:LOCALAPPDATA\Programs\LYRA)..." -ForegroundColor Cyan
    Start-Process -FilePath $SetupTmp -Wait
    Remove-Item $SetupTmp -Force -ErrorAction SilentlyContinue
    exit 0
} catch {
    Write-Host "[!] Setup.exe fallback to source installer: $($_.Exception.Message)" -ForegroundColor Yellow
}

$BatTmp = Join-Path $env:TEMP "Install_LYRA_AI.bat"
Write-Host "[*] Downloading Install_LYRA_AI.bat..." -ForegroundColor Cyan
Invoke-WebRequest -Uri $BatUrl -OutFile $BatTmp -UseBasicParsing
cmd.exe /c "`"$BatTmp`""
Remove-Item $BatTmp -Force -ErrorAction SilentlyContinue
