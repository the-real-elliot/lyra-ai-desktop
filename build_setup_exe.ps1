param([switch]$Public)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$LyraExe = Join-Path $Root "dist\Lyra.exe"
if (-not (Test-Path $LyraExe)) {
    throw "dist\Lyra.exe not found at $LyraExe"
}

$Stage = Join-Path $Root "_iexpress_stage"
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

try {
    Copy-Item $LyraExe (Join-Path $Stage "Lyra.exe") -Force
    Copy-Item (Join-Path $Root "setup_freellmapi.ps1") (Join-Path $Stage "setup_freellmapi.ps1") -Force
    Copy-Item (Join-Path $Root "Toggle Desktop App.bat") (Join-Path $Stage "Toggle Desktop App.bat") -Force
    Copy-Item (Join-Path $Root "Toggle Localhost Server.bat") (Join-Path $Stage "Toggle Localhost Server.bat") -Force

    if ($Public) {
        # Secret-free public build for GitHub Releases
        Copy-Item (Join-Path $Root "data\settings.example.json") (Join-Path $Stage "settings.example.json") -Force
        Copy-Item (Join-Path $Root "data\voice_config.example.json") (Join-Path $Stage "voice_config.example.json") -Force
    } else {
        # Local personal setup packaging (sanitize workspace to relative ./workspace)
        $SettingsSrc = Join-Path $Root "data\settings.json"
        $VoiceSrc = Join-Path $Root "data\voice_config.json"
        if (Test-Path $SettingsSrc) {
            $cfgObj = Get-Content $SettingsSrc -Raw | ConvertFrom-Json
            $cfgObj.workspace = "./workspace"
            [System.IO.File]::WriteAllText((Join-Path $Stage "settings.json"), ($cfgObj | ConvertTo-Json -Depth 10), (New-Object System.Text.UTF8Encoding($false)))
        }
        if (Test-Path $VoiceSrc) { Copy-Item $VoiceSrc (Join-Path $Stage "voice_config.json") -Force }
    }

    $SetupShortcutsPs = @'
$ErrorActionPreference = "Stop"
$inst = Join-Path $env:LOCALAPPDATA "Programs\LYRA"
$desk = [Environment]::GetFolderPath("Desktop")
$prog = Join-Path ([Environment]::GetFolderPath("Programs")) "LYRA"
New-Item -ItemType Directory -Force -Path $inst | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $inst "data") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $inst "workspace") | Out-Null
New-Item -ItemType Directory -Force -Path $prog | Out-Null

# Migrate older installed settings safely without wiping user API keys
$cfgFile = Join-Path $inst "data\settings.json"
if (Test-Path $cfgFile) {
    try {
        $cfg = Get-Content $cfgFile -Raw | ConvertFrom-Json
        $changed = $false
        $ws = [string]($cfg.workspace)
        if (-not $ws -or ($ws -match "\\Users\\([^\\]+)\\" -and $Matches[1].ToLower() -ne $env:USERNAME.ToLower())) {
            $cfg.workspace = "./workspace"
            $changed = $true
        }
        if ($cfg.max_steps -eq 25) { $cfg.max_steps = 0; $changed = $true }
        if ($cfg.max_tokens -lt 16384) { $cfg.max_tokens = 16384; $changed = $true }
        if ($changed) {
            [System.IO.File]::WriteAllText($cfgFile, ($cfg | ConvertTo-Json -Depth 10), (New-Object System.Text.UTF8Encoding($false)))
        }
    } catch {}
}

$deskLnk = Join-Path $desk "LYRA.lnk"
$deskServerLnk = Join-Path $desk "LYRA Localhost Server.lnk"
$progLnk = Join-Path $prog "LYRA.lnk"
$progServerLnk = Join-Path $prog "LYRA Localhost Server.lnk"
$progDeskToggleLnk = Join-Path $prog "LYRA Toggle Desktop.lnk"
$unBat = Join-Path $inst "Uninstall_LYRA.bat"
$target = Join-Path $inst "Lyra.exe"
$srvBat = Join-Path $inst "Toggle Localhost Server.bat"
$deskBat = Join-Path $inst "Toggle Desktop App.bat"

$wsh = New-Object -ComObject WScript.Shell
foreach ($p in @($deskLnk, $progLnk)) {
    $s = $wsh.CreateShortcut($p)
    $s.TargetPath = $target
    $s.Arguments = "--desktop"
    $s.WorkingDirectory = $inst
    $s.Description = "LYRA Desktop App (:8765)"
    $s.Save()
}
if (Test-Path $srvBat) {
    foreach ($p in @($deskServerLnk, $progServerLnk)) {
        $ss = $wsh.CreateShortcut($p)
        $ss.TargetPath = $srvBat
        $ss.WorkingDirectory = $inst
        $ss.Description = "Toggle LYRA Localhost Server (:8766 + Chrome)"
        $ss.Save()
    }
}
if (Test-Path $deskBat) {
    $dt = $wsh.CreateShortcut($progDeskToggleLnk)
    $dt.TargetPath = $deskBat
    $dt.WorkingDirectory = $inst
    $dt.Description = "Toggle LYRA Desktop App (:8765)"
    $dt.Save()
}

$unLines = @(
    "@echo off",
    "del /f /q `"$deskLnk`" >nul 2>&1",
    "del /f /q `"$deskServerLnk`" >nul 2>&1",
    "rmdir /s /q `"$prog`" >nul 2>&1",
    "reg delete HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\LYRA_AI_Desktop /f >nul 2>&1",
    "echo LYRA shortcuts removed. Program files are in %LOCALAPPDATA%\Programs\LYRA."
)
Set-Content -Path $unBat -Value ($unLines -join "`r`n") -Encoding ASCII

$us = $wsh.CreateShortcut((Join-Path $prog "Uninstall LYRA.lnk"))
$us.TargetPath = $unBat
$us.WorkingDirectory = $inst
$us.Save()

$rk = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LYRA_AI_Desktop"
New-Item -Path $rk -Force | Out-Null
Set-ItemProperty -Path $rk -Name "DisplayName" -Value "LYRA - Autonomous Desktop AI"
Set-ItemProperty -Path $rk -Name "Publisher" -Value "LYRA AI"
Set-ItemProperty -Path $rk -Name "DisplayVersion" -Value "2.1.0"
Set-ItemProperty -Path $rk -Name "InstallLocation" -Value $inst
Set-ItemProperty -Path $rk -Name "UninstallString" -Value "`"$unBat`""
'@
    Set-Content -Path (Join-Path $Stage "setup_shortcuts.ps1") -Value $SetupShortcutsPs -Encoding UTF8

    $SetupCmd = @'
@echo off
setlocal EnableExtensions
set "SRC=%~dp0"
set "INST=%LOCALAPPDATA%\Programs\LYRA"
echo =================================================
echo   LYRA Desktop AI - Setup and In-Place Updater
echo =================================================
if not exist "%INST%\data" mkdir "%INST%\data"

echo [1/4] Installing / Updating LYRA executable...
taskkill /f /im Lyra.exe >nul 2>&1
timeout /t 1 /nobreak >nul
copy /y "%SRC%Lyra.exe" "%INST%\Lyra.exe" >nul
if errorlevel 1 (
    echo [ERR] Could not write %INST%\Lyra.exe
    pause
    exit /b 1
)

echo [2/4] Installing FreeLLMAPI config, toggles and voice profile...
copy /y "%SRC%setup_freellmapi.ps1" "%INST%\setup_freellmapi.ps1" >nul
if exist "%SRC%Toggle Desktop App.bat" copy /y "%SRC%Toggle Desktop App.bat" "%INST%\Toggle Desktop App.bat" >nul
if exist "%SRC%Toggle Localhost Server.bat" copy /y "%SRC%Toggle Localhost Server.bat" "%INST%\Toggle Localhost Server.bat" >nul
if exist "%SRC%settings.json" if not exist "%INST%\data\settings.json" copy /y "%SRC%settings.json" "%INST%\data\settings.json" >nul
if exist "%SRC%voice_config.json" if not exist "%INST%\data\voice_config.json" copy /y "%SRC%voice_config.json" "%INST%\data\voice_config.json" >nul
if exist "%SRC%settings.example.json" if not exist "%INST%\data\settings.json" copy /y "%SRC%settings.example.json" "%INST%\data\settings.json" >nul
if exist "%SRC%voice_config.example.json" if not exist "%INST%\data\voice_config.json" copy /y "%SRC%voice_config.example.json" "%INST%\data\voice_config.json" >nul

if not exist "%INST%\freellmapi-desktop\FreeLLMAPI.exe" (
    for %%D in ("%LOCALAPPDATA%\Programs\freellmapi" "%LOCALAPPDATA%\Programs\FreeLLMAPI" "%ProgramFiles%\FreeLLMAPI") do (
        if exist "%%~D\FreeLLMAPI.exe" if not exist "%INST%\freellmapi-desktop\FreeLLMAPI.exe" (
            cmd /c mklink /J "%INST%\freellmapi-desktop" "%%~D" >nul 2>&1
        )
    )
)

echo [3/4] Checking FreeLLMAPI local gateway...
powershell -NoProfile -ExecutionPolicy Bypass -File "%INST%\setup_freellmapi.ps1"

echo [4/4] Creating Desktop and Start Menu shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -File "%SRC%setup_shortcuts.ps1"

echo [OK] Installed at: %INST%
echo [OK] Desktop shortcut created: LYRA.lnk
if not "%LYRA_NO_LAUNCH%"=="1" (
    echo [*] Launching LYRA...
    start "" /d "%INST%" "%INST%\Lyra.exe"
)
exit /b 0
'@
    Set-Content -Path (Join-Path $Stage "setup_run.cmd") -Value $SetupCmd -Encoding ASCII

    if ($Public) {
        $TargetExe = Join-Path $Root "dist\LYRA_Setup_Public.exe"
        if (Test-Path $TargetExe) { Remove-Item $TargetExe -Force }
    } else {
        $TargetExe = Join-Path $Root "setup.exe"
        $DistSetup = Join-Path $Root "dist\LYRA_Setup.exe"
        if (Test-Path $TargetExe) { Remove-Item $TargetExe -Force }
    }

    $files = Get-ChildItem -Path $Stage -File | Sort-Object Name
    $fileDefs = @()
    $fileRefs = @()
    for ($i = 0; $i -lt $files.Count; $i++) {
        $fileDefs += "FILE$i=""$($files[$i].Name)"""
        $fileRefs += "%FILE$i%="
    }

    $SedPath = Join-Path $Stage "lyra_setup.sed"
    $Sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=0
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$TargetExe
FriendlyName=LYRA Desktop AI Setup
AppLaunched=cmd.exe /c setup_run.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles
[Strings]
$($fileDefs -join "`r`n")
[SourceFiles]
SourceFiles0=$Stage\
[SourceFiles0]
$($fileRefs -join "`r`n")
"@
    Set-Content -Path $SedPath -Value $Sed -Encoding ASCII

    Write-Host "[*] Packing setup.exe with Windows IExpress (no rebuild)..." -ForegroundColor Cyan
    $proc = Start-Process -FilePath "C:\Windows\System32\iexpress.exe" -ArgumentList "/N", "/Q", $SedPath -Wait -PassThru -NoNewWindow
    if ($proc.ExitCode -ne 0 -or -not (Test-Path $TargetExe)) {
        throw "IExpress failed with exit code $($proc.ExitCode)"
    }
    if ($Public) {
        Write-Host "[OK] Built secret-free public installer: $TargetExe" -ForegroundColor Green
    } else {
        Copy-Item $TargetExe $DistSetup -Force
        Write-Host "[OK] Built setup.exe: $TargetExe" -ForegroundColor Green
        Write-Host "[OK] Built dist copy: $DistSetup" -ForegroundColor Green
    }
}
finally {
    if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force -ErrorAction SilentlyContinue }
}
