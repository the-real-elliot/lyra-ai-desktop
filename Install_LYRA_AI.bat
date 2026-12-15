@echo off
:: ============================================================================
:: LYRA AI DESKTOP - SINGLE-FILE ANTIGRAVITY & WINDOWS INSTALLER
:: Give this single file to Antigravity OR double-click it on any Windows PC.
:: Installs LYRA into %LOCALAPPDATA%\Programs\LYRA with Desktop & Start Menu
:: shortcuts, Python dependencies (when needed), and Windows Uninstall support.
:: ============================================================================
setlocal
set "__LYRA_BAT=%~f0"
echo =================================================
echo   LYRA AI Desktop - One-File Windows Installer
echo =================================================
powershell -NoProfile -ExecutionPolicy Bypass -Command "$raw=[System.IO.File]::ReadAllText($env:__LYRA_BAT); $sep='#__LYRA_'+'PS_START__'; $part=$raw.Split([string[]]@($sep),[System.StringSplitOptions]::None)[1]; Invoke-Expression $part"
set "ERR=%ERRORLEVEL%"
if not "%ERR%"=="0" (
    echo [ERR] Installer exited with code %ERR%.
    pause
    exit /b %ERR%
)
echo [OK] LYRA installation finished!
exit /b 0

#__LYRA_PS_START__
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$RepoBase = "https://github.com/the-real-elliot/lyra-ai-desktop"
$RepoZip = "https://github.com/the-real-elliot/lyra-ai-desktop/archive/refs/heads/main.zip"
$SetupExeUrl = "$RepoBase/releases/latest/download/LYRA_Setup.exe"
$BatDir = if ($env:__LYRA_BAT) { Split-Path -Parent $env:__LYRA_BAT } else { (Get-Location).Path }
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\LYRA"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

function Resolve-LocalSource {
    $candidates = @(
        $BatDir,
        (Get-Location).Path,
        (Join-Path $env:USERPROFILE ".gemini\antigravity\scratch\pc-ai-agent")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path (Join-Path $c "app\server.py")) -and (Test-Path (Join-Path $c "launch_desktop.py"))) {
            return $c
        }
    }
    return $null
}

function Find-Python {
    foreach ($cmd in @("py", "python", "python3")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found) {
            return $cmd
        }
    }
    return $null
}

$LocalSrc = Resolve-LocalSource
$TargetExe = $null
$WorkingDir = $InstallDir
$LaunchArgs = ""

$BundledExe = if ($LocalSrc) { Join-Path $LocalSrc "dist\Lyra.exe" } else { Join-Path $BatDir "Lyra.exe" }
if ($BundledExe -and (Test-Path $BundledExe)) {
    Write-Host "[1/4] Installing / Updating standalone Lyra.exe in $InstallDir..." -ForegroundColor Cyan
    taskkill /f /im Lyra.exe 2>$null | Out-Null
    Start-Sleep -Milliseconds 700
    Copy-Item -Path $BundledExe -Destination (Join-Path $InstallDir "Lyra.exe") -Force
    $DataDir = Join-Path $InstallDir "data"
    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
    $SetupPs = if ($LocalSrc) { Join-Path $LocalSrc "setup_freellmapi.ps1" } else { Join-Path $BatDir "setup_freellmapi.ps1" }
    if (Test-Path $SetupPs) { Copy-Item $SetupPs (Join-Path $InstallDir "setup_freellmapi.ps1") -Force }
    $TargetExe = Join-Path $InstallDir "Lyra.exe"
    $WorkingDir = $InstallDir
} elseif ($LocalSrc -and (Test-Path (Join-Path $LocalSrc ".venv\Scripts\pythonw.exe"))) {
    Write-Host "[1/4] Linking local LYRA environment from $LocalSrc..." -ForegroundColor Cyan
    $TargetExe = Join-Path $LocalSrc ".venv\Scripts\pythonw.exe"
    $LaunchArgs = "`"$LocalSrc\launch_desktop.py`""
    $WorkingDir = $LocalSrc
} else {
    $PyCmd = Find-Python
    if (-not $PyCmd -and -not $env:LYRA_FORCE_SOURCE) {
        try {
            Write-Host "[1/4] Downloading 1-click LYRA_Setup.exe from GitHub Releases..." -ForegroundColor Cyan
            $SetupTmp = Join-Path $InstallDir "LYRA_Setup.exe"
            Invoke-WebRequest -Uri $SetupExeUrl -OutFile $SetupTmp -UseBasicParsing
            Start-Process -FilePath $SetupTmp -Wait
            Remove-Item $SetupTmp -Force -ErrorAction SilentlyContinue
            exit 0
        } catch {
            Write-Host "[*] Setup.exe fallback to source install..." -ForegroundColor Yellow
        }
    }
    $AppSrc = Join-Path $InstallDir "app"
    Write-Host "[1/4] Downloading latest LYRA source from GitHub..." -ForegroundColor Cyan
    $ZipFile = Join-Path $InstallDir "lyra_release.zip"
    $ExtractTmp = Join-Path $InstallDir "_extract_tmp"
    if (Test-Path $ExtractTmp) { Remove-Item $ExtractTmp -Recurse -Force }
    Invoke-WebRequest -Uri $RepoZip -OutFile $ZipFile -UseBasicParsing
    Expand-Archive -Path $ZipFile -DestinationPath $ExtractTmp -Force
    Remove-Item $ZipFile -Force -ErrorAction SilentlyContinue
    $Inner = Get-ChildItem -Path $ExtractTmp -Directory | Select-Object -First 1
    if (Test-Path $AppSrc) {
        Get-ChildItem -Path $Inner.FullName | ForEach-Object {
            if ($_.Name -notin @("data", ".env", ".venv", "workspace")) {
                Copy-Item -Path $_.FullName -Destination (Join-Path $AppSrc $_.Name) -Recurse -Force
            }
        }
    } else {
        Move-Item -Path $Inner.FullName -Destination $AppSrc
    }
    Remove-Item $ExtractTmp -Recurse -Force -ErrorAction SilentlyContinue

    if (-not $PyCmd) {
        $Winget = Get-Command winget -ErrorAction SilentlyContinue
        if ($Winget) {
            Write-Host "[2/4] Installing Python 3.12 via winget..." -ForegroundColor Yellow
            & winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
            $PyCmd = Find-Python
        }
    }
    if (-not $PyCmd) { throw "Python 3.11+ is required (or download LYRA_Setup.exe directly from GitHub Releases)." }

    $VenvDir = Join-Path $AppSrc ".venv"
    if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
        Write-Host "[2/4] Creating Python virtual environment..." -ForegroundColor Cyan
        if ($PyCmd -eq "py") { & py -3 -m venv $VenvDir } else { & $PyCmd -m venv $VenvDir }
    }
    $VenvPy = Join-Path $VenvDir "Scripts\python.exe"
    Write-Host "[3/4] Installing LYRA dependencies (may take 1-2 minutes on first install)..." -ForegroundColor Cyan
    & $VenvPy -m pip install --upgrade pip --quiet
    & $VenvPy -m pip install -r (Join-Path $AppSrc "requirements.txt") --quiet

    $DataDir = Join-Path $AppSrc "data"
    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
    foreach ($pair in @(@("settings.example.json","settings.json"), @("voice_config.example.json","voice_config.json"))) {
        $srcEx = Join-Path $DataDir $pair[0]
        $dstCfg = Join-Path $DataDir $pair[1]
        if ((Test-Path $srcEx) -and (-not (Test-Path $dstCfg))) {
            Copy-Item $srcEx $dstCfg -Force
        }
    }
    $SetupScript = Join-Path $AppSrc "setup_freellmapi.ps1"
    if (Test-Path $SetupScript) {
        powershell -NoProfile -ExecutionPolicy Bypass -File $SetupScript
    }

    $TargetExe = Join-Path $VenvDir "Scripts\pythonw.exe"
    $LaunchArgs = "`"$AppSrc\launch_desktop.py`""
    $WorkingDir = $AppSrc
}

Write-Host "[4/4] Creating Desktop & Start Menu shortcuts + Uninstaller..." -ForegroundColor Cyan
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$ProgramsDir = Join-Path ([Environment]::GetFolderPath("Programs")) "LYRA"
$StartupDir = [Environment]::GetFolderPath("Startup")
New-Item -ItemType Directory -Force -Path $ProgramsDir | Out-Null

$DesktopLnk = Join-Path $DesktopDir "LYRA.lnk"
$ServerDesktopLnk = Join-Path $DesktopDir "LYRA Localhost Server.lnk"
$StartupLnk = Join-Path $StartupDir "LYRA.lnk"
$UninstallBat = Join-Path $InstallDir "Uninstall_LYRA.bat"

$UninstallLines = @(
    "@echo off",
    "echo Uninstalling LYRA AI Desktop shortcuts...",
    "del /f /q `"$DesktopLnk`" >nul 2>&1",
    "del /f /q `"$ServerDesktopLnk`" >nul 2>&1",
    "del /f /q `"$StartupLnk`" >nul 2>&1",
    "rmdir /s /q `"$ProgramsDir`" >nul 2>&1",
    "reg delete HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\LYRA_AI_Desktop /f >nul 2>&1",
    "echo Removed LYRA shortcuts. Program files kept safe in %LOCALAPPDATA%\Programs\LYRA.",
    "pause"
)
Set-Content -Path $UninstallBat -Value ($UninstallLines -join "`r`n") -Encoding ASCII

$Wsh = New-Object -ComObject WScript.Shell
    foreach ($lnkPath in @($DesktopLnk, (Join-Path $ProgramsDir "LYRA.lnk"))) {
        $sc = $Wsh.CreateShortcut($lnkPath)
        $sc.TargetPath = $TargetExe
        $sc.Arguments = if ($LaunchArgs) { "$LaunchArgs --desktop" } else { "--desktop" }
        $sc.WorkingDirectory = $WorkingDir
        $sc.Description = "LYRA Desktop App (:8765)"
        $sc.Save()
    }
    $srvBatSrc = if ($LocalSrc) { Join-Path $LocalSrc "Toggle Localhost Server.bat" } else { Join-Path $BatDir "Toggle Localhost Server.bat" }
    $deskBatSrc = if ($LocalSrc) { Join-Path $LocalSrc "Toggle Desktop App.bat" } else { Join-Path $BatDir "Toggle Desktop App.bat" }
    if (Test-Path $srvBatSrc) { Copy-Item $srvBatSrc (Join-Path $InstallDir "Toggle Localhost Server.bat") -Force }
    if (Test-Path $deskBatSrc) { Copy-Item $deskBatSrc (Join-Path $InstallDir "Toggle Desktop App.bat") -Force }
    if (Test-Path (Join-Path $InstallDir "Toggle Localhost Server.bat")) {
        foreach ($sLnk in @($ServerDesktopLnk, (Join-Path $ProgramsDir "LYRA Localhost Server.lnk"))) {
            $ssc = $Wsh.CreateShortcut($sLnk)
            $ssc.TargetPath = Join-Path $InstallDir "Toggle Localhost Server.bat"
            $ssc.WorkingDirectory = $InstallDir
            $ssc.Description = "Toggle LYRA Localhost Server (:8766 + Chrome)"
            $ssc.Save()
        }
    }

$UnSc = $Wsh.CreateShortcut((Join-Path $ProgramsDir "Uninstall LYRA.lnk"))
$UnSc.TargetPath = $UninstallBat
$UnSc.WorkingDirectory = $InstallDir
$UnSc.Save()

$RegKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LYRA_AI_Desktop"
New-Item -Path $RegKey -Force | Out-Null
Set-ItemProperty -Path $RegKey -Name "DisplayName" -Value "LYRA - Autonomous Desktop AI"
Set-ItemProperty -Path $RegKey -Name "Publisher" -Value "LYRA AI"
Set-ItemProperty -Path $RegKey -Name "DisplayVersion" -Value "2.0.0"
Set-ItemProperty -Path $RegKey -Name "InstallLocation" -Value $InstallDir
Set-ItemProperty -Path $RegKey -Name "UninstallString" -Value "`"$UninstallBat`""

Write-Host "[OK] Installed to: $InstallDir" -ForegroundColor Green
Write-Host "[OK] Desktop shortcut: $DesktopLnk" -ForegroundColor Green
Write-Host "[*] Launching LYRA..." -ForegroundColor Cyan
if ($LaunchArgs) {
    Start-Process -FilePath $TargetExe -ArgumentList $LaunchArgs -WorkingDirectory $WorkingDir
} else {
    Start-Process -FilePath $TargetExe -WorkingDirectory $WorkingDir
}
