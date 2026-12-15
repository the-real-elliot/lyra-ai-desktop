param([switch]$FromSource)
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

Write-Host "===============================================" -ForegroundColor Cyan
Write-Host "  LYRA Desktop AI OS - One-Click Installer" -ForegroundColor Cyan
Write-Host "===============================================" -ForegroundColor Cyan

$Repo = "https://github.com/the-real-elliot/lyra-ai-desktop"
$ReleaseExeUrl = "$Repo/releases/latest/download/LYRA_Setup.exe"
$BatUrl = "$Repo/raw/main/Install_LYRA_AI.bat"

if (-not $FromSource) {
    $SetupTmp = Join-Path $env:TEMP "LYRA_Setup.exe"
    try {
        Write-Host "[1/2] Downloading LYRA_Setup.exe for your Windows profile..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri $ReleaseExeUrl -OutFile $SetupTmp -UseBasicParsing
        Write-Host "[2/2] Running LYRA_Setup.exe (installs to $env:LOCALAPPDATA\Programs\LYRA)..." -ForegroundColor Cyan
        Start-Process -FilePath $SetupTmp -Wait
        Remove-Item $SetupTmp -Force -ErrorAction SilentlyContinue
        exit 0
    } catch {
        Write-Host "[!] Setup.exe download fallback to source installer: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

$BatTmp = Join-Path $env:TEMP "Install_LYRA_AI.bat"
Write-Host "[*] Downloading Install_LYRA_AI.bat..." -ForegroundColor Cyan
Invoke-WebRequest -Uri $BatUrl -OutFile $BatTmp -UseBasicParsing
cmd.exe /c "`"$BatTmp`""
Remove-Item $BatTmp -Force -ErrorAction SilentlyContinue
