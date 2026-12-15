"""Native Windows PC installer, shortcut manager, and single-file Antigravity bundle generator."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.config import APP_VERSION, BASE_DIR, RESOURCE_DIR


REPO_URL = "https://github.com/the-real-elliot/lyra-ai-desktop"
UNINSTALL_REG_PATH = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\LYRA_AI_Desktop"
INSTALLER_FILENAME = "Install_LYRA_AI.bat"


def _win_no_window() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _default_install_dir() -> Path:
    local_app = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "Programs" / "LYRA"


def _get_shell_folders() -> dict[str, Path]:
    """Resolve user Desktop, Start Menu Programs, and Startup folders (OneDrive-safe)."""
    fallback = {
        "desktop": Path.home() / "Desktop",
        "programs": Path(os.getenv("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs",
        "startup": Path(os.getenv("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup",
    }
    ps = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "Write-Output ([Environment]::GetFolderPath('Desktop'));"
        "Write-Output ([Environment]::GetFolderPath('Programs'));"
        "Write-Output ([Environment]::GetFolderPath('Startup'))"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_win_no_window(),
        )
        lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
        if len(lines) >= 3:
            return {
                "desktop": Path(lines[0]),
                "programs": Path(lines[1]),
                "startup": Path(lines[2]),
            }
    except Exception:
        pass
    return fallback


def _ps_quote(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def generate_antigravity_installer_script(repo_url: str = REPO_URL) -> str:
    """Return a zero-dependency single-file Windows & Antigravity installer (.bat + PowerShell)."""
    tpl = r'''@echo off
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
$RepoBase = "__REPO_BASE__"
$RepoZip = "__REPO_ZIP__"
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
'''
    return tpl.replace("__REPO_BASE__", repo_url.rstrip("/")).replace(
        "__REPO_ZIP__", f"{repo_url.rstrip('/')}/archive/refs/heads/main.zip"
    )


def sync_installer_file(dest_dir: Path | None = None) -> Path:
    """Write Install_LYRA_AI.bat to the repository root (and return its path)."""
    target_dir = dest_dir or BASE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / INSTALLER_FILENAME
    out_path.write_text(generate_antigravity_installer_script(), encoding="utf-8")
    return out_path


def get_install_status(install_dir_override: Path | None = None) -> dict[str, Any]:
    """Inspect real on-disk installation state, shortcuts, standalone exe, and batch installer."""
    install_dir = install_dir_override or _default_install_dir()
    folders = _get_shell_folders()
    desktop_lnk = folders["desktop"] / "LYRA.lnk"
    start_lnk = folders["programs"] / "LYRA" / "LYRA.lnk"
    startup_lnk = folders["startup"] / "LYRA.lnk"
    installed_exe = install_dir / "Lyra.exe"
    uninstall_bat = install_dir / "Uninstall_LYRA.bat"

    dist_exe = BASE_DIR / "dist" / "Lyra.exe"
    if not dist_exe.exists():
        dist_exe = RESOURCE_DIR / "dist" / "Lyra.exe"
    bat_file = BASE_DIR / INSTALLER_FILENAME

    return {
        "installed": installed_exe.exists() or uninstall_bat.exists() or desktop_lnk.exists(),
        "install_dir": str(install_dir),
        "installed_exe_exists": installed_exe.exists(),
        "desktop_shortcut": str(desktop_lnk),
        "desktop_shortcut_exists": desktop_lnk.exists(),
        "start_menu_shortcut": str(start_lnk),
        "start_menu_shortcut_exists": start_lnk.exists(),
        "startup_shortcut_exists": startup_lnk.exists(),
        "dist_exe_exists": dist_exe.exists(),
        "dist_exe_size_mb": round(dist_exe.stat().st_size / (1024 * 1024), 1) if dist_exe.exists() else 0.0,
        "installer_file": str(bat_file),
        "installer_file_exists": bat_file.exists(),
    }


def _create_windows_shortcut(lnk_path: Path, target_path: str, args: str, working_dir: str, desc: str) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$w = New-Object -ComObject WScript.Shell; "
        f"$s = $w.CreateShortcut({_ps_quote(str(lnk_path))}); "
        f"$s.TargetPath = {_ps_quote(target_path)}; "
        f"$s.Arguments = {_ps_quote(args)}; "
        f"$s.WorkingDirectory = {_ps_quote(working_dir)}; "
        f"$s.Description = {_ps_quote(desc)}; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=_win_no_window(),
    )


def install_on_windows(
    run_at_startup: bool = False,
    install_dir_override: Path | None = None,
    desktop_dir_override: Path | None = None,
    programs_dir_override: Path | None = None,
    startup_dir_override: Path | None = None,
    register_arp: bool = True,
) -> dict[str, Any]:
    """Install LYRA locally on Windows: program files, Desktop/Start Menu shortcuts & ARP uninstall."""
    install_dir = install_dir_override or _default_install_dir()
    install_dir.mkdir(parents=True, exist_ok=True)

    folders = _get_shell_folders()
    desktop_dir = desktop_dir_override or folders["desktop"]
    programs_dir = (programs_dir_override or folders["programs"]) / "LYRA"
    startup_dir = startup_dir_override or folders["startup"]

    installer_bat = sync_installer_file(BASE_DIR)
    shutil.copy2(installer_bat, install_dir / INSTALLER_FILENAME)

    dist_exe = BASE_DIR / "dist" / "Lyra.exe"
    venv_pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    target_exe = ""
    launch_args = ""
    work_dir = str(install_dir)

    if dist_exe.exists():
        installed_exe = install_dir / "Lyra.exe"
        if dist_exe.resolve() != installed_exe.resolve():
            try:
                shutil.copy2(dist_exe, installed_exe)
            except PermissionError:
                if not installed_exe.exists():
                    raise
        inst_data = install_dir / "data"
        inst_data.mkdir(parents=True, exist_ok=True)
        setup_ps = BASE_DIR / "setup_freellmapi.ps1"
        if setup_ps.exists():
            shutil.copy2(setup_ps, install_dir / "setup_freellmapi.ps1")
        for cfg_name in ("settings.json", "voice_config.json"):
            src_cfg = BASE_DIR / "data" / cfg_name
            dst_cfg = inst_data / cfg_name
            if src_cfg.exists() and not dst_cfg.exists():
                if cfg_name == "settings.json":
                    import json as _json
                    try:
                        parsed = _json.loads(src_cfg.read_text(encoding="utf-8"))
                        parsed["workspace"] = "./workspace"
                        dst_cfg.write_text(_json.dumps(parsed, indent=2), encoding="utf-8")
                    except Exception:
                        shutil.copy2(src_cfg, dst_cfg)
                else:
                    shutil.copy2(src_cfg, dst_cfg)
        for bat_name in ("Toggle Desktop App.bat", "Toggle Localhost Server.bat"):
            src_bat = BASE_DIR / bat_name
            if src_bat.exists():
                shutil.copy2(src_bat, install_dir / bat_name)
        target_exe = str(installed_exe)
        launch_args = "--desktop"
        work_dir = str(install_dir)
    elif venv_pyw.exists() and (BASE_DIR / "launch_desktop.py").exists():
        for bat_name in ("Toggle Desktop App.bat", "Toggle Localhost Server.bat"):
            src_bat = BASE_DIR / bat_name
            if src_bat.exists():
                shutil.copy2(src_bat, install_dir / bat_name)
        target_exe = str(venv_pyw)
        launch_args = f'"{BASE_DIR / "launch_desktop.py"}" --desktop'
        work_dir = str(BASE_DIR)
    else:
        return {
            "ok": False,
            "error": "Neither dist/Lyra.exe nor .venv pythonw launcher found. Run build_desktop_exe.bat first.",
        }

    desktop_lnk = desktop_dir / "LYRA.lnk"
    server_desktop_lnk = desktop_dir / "LYRA Localhost Server.lnk"
    start_lnk = programs_dir / "LYRA.lnk"
    start_server_lnk = programs_dir / "LYRA Localhost Server.lnk"
    start_toggle_desktop_lnk = programs_dir / "LYRA Toggle Desktop.lnk"
    uninstall_lnk = programs_dir / "Uninstall LYRA.lnk"
    startup_lnk = startup_dir / "LYRA.lnk"
    uninstall_bat = install_dir / "Uninstall_LYRA.bat"

    uninstall_bat.write_text(
        "\r\n".join(
            [
                "@echo off",
                "echo Uninstalling LYRA AI Desktop...",
                f'del /f /q "{desktop_lnk}" >nul 2>&1',
                f'del /f /q "{server_desktop_lnk}" >nul 2>&1',
                f'del /f /q "{startup_lnk}" >nul 2>&1',
                f'rmdir /s /q "{programs_dir}" >nul 2>&1',
                f'reg delete "{UNINSTALL_REG_PATH}" /f >nul 2>&1',
                f'echo Removed shortcuts. Program directory kept at "{install_dir}".',
            ]
        )
        + "\r\n",
        encoding="utf-8",
    )

    _create_windows_shortcut(desktop_lnk, target_exe, launch_args, work_dir, "LYRA Desktop App (:8765)")
    _create_windows_shortcut(start_lnk, target_exe, launch_args, work_dir, "LYRA Desktop App (:8765)")
    _create_windows_shortcut(uninstall_lnk, str(uninstall_bat), "", str(install_dir), "Uninstall LYRA")
    if (install_dir / "Toggle Localhost Server.bat").exists():
        _create_windows_shortcut(
            server_desktop_lnk,
            str(install_dir / "Toggle Localhost Server.bat"),
            "",
            str(install_dir),
            "Toggle LYRA Localhost Server (:8766 + Chrome)",
        )
        _create_windows_shortcut(
            start_server_lnk,
            str(install_dir / "Toggle Localhost Server.bat"),
            "",
            str(install_dir),
            "Toggle LYRA Localhost Server (:8766 + Chrome)",
        )
    if (install_dir / "Toggle Desktop App.bat").exists():
        _create_windows_shortcut(
            start_toggle_desktop_lnk,
            str(install_dir / "Toggle Desktop App.bat"),
            "",
            str(install_dir),
            "Toggle LYRA Desktop App (:8765)",
        )

    if run_at_startup:
        _create_windows_shortcut(startup_lnk, target_exe, launch_args, work_dir, "LYRA Startup")
    elif startup_lnk.exists():
        startup_lnk.unlink(missing_ok=True)

    if register_arp:
        reg_ps = (
            f"New-Item -Path 'Registry::{UNINSTALL_REG_PATH}' -Force | Out-Null; "
            f"Set-ItemProperty -Path 'Registry::{UNINSTALL_REG_PATH}' -Name 'DisplayName' -Value 'LYRA — Autonomous Desktop AI'; "
            f"Set-ItemProperty -Path 'Registry::{UNINSTALL_REG_PATH}' -Name 'Publisher' -Value 'LYRA AI'; "
            f"Set-ItemProperty -Path 'Registry::{UNINSTALL_REG_PATH}' -Name 'DisplayVersion' -Value '{APP_VERSION}'; "
            f"Set-ItemProperty -Path 'Registry::{UNINSTALL_REG_PATH}' -Name 'InstallLocation' -Value {_ps_quote(str(install_dir))}; "
            f"Set-ItemProperty -Path 'Registry::{UNINSTALL_REG_PATH}' -Name 'UninstallString' -Value {_ps_quote(str(uninstall_bat))}"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", reg_ps],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=_win_no_window(),
        )

    return {
        "ok": True,
        "install_dir": str(install_dir),
        "target_exe": target_exe,
        "desktop_shortcut": str(desktop_lnk),
        "start_menu_shortcut": str(start_lnk),
        "startup_enabled": run_at_startup,
        "installer_file": str(installer_bat),
    }


def export_installer_to_desktop(desktop_dir_override: Path | None = None) -> dict[str, Any]:
    """Generate and copy the single-file Install_LYRA_AI.bat directly onto Desktop."""
    src = sync_installer_file(BASE_DIR)
    desktop_dir = desktop_dir_override or _get_shell_folders()["desktop"]
    desktop_dir.mkdir(parents=True, exist_ok=True)
    dest = desktop_dir / INSTALLER_FILENAME
    shutil.copy2(src, dest)
    return {"ok": True, "path": str(dest), "source_path": str(src), "bytes": dest.stat().st_size}


def uninstall_from_windows(
    install_dir_override: Path | None = None,
    desktop_dir_override: Path | None = None,
    programs_dir_override: Path | None = None,
    startup_dir_override: Path | None = None,
    remove_arp: bool = True,
) -> dict[str, Any]:
    """Remove Desktop, Start Menu, Startup shortcuts and registry uninstall entry cleanly."""
    install_dir = install_dir_override or _default_install_dir()
    folders = _get_shell_folders()
    desktop_lnk = (desktop_dir_override or folders["desktop"]) / "LYRA.lnk"
    server_desktop_lnk = (desktop_dir_override or folders["desktop"]) / "LYRA Localhost Server.lnk"
    programs_dir = (programs_dir_override or folders["programs"]) / "LYRA"
    startup_lnk = (startup_dir_override or folders["startup"]) / "LYRA.lnk"

    for p in (desktop_lnk, server_desktop_lnk, startup_lnk):
        p.unlink(missing_ok=True)
    if programs_dir.exists():
        shutil.rmtree(programs_dir, ignore_errors=True)
    if remove_arp:
        subprocess.run(
            ["reg", "delete", UNINSTALL_REG_PATH, "/f"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=_win_no_window(),
        )
    if (install_dir / "Uninstall_LYRA.bat").exists():
        (install_dir / "Uninstall_LYRA.bat").unlink(missing_ok=True)
    return {"ok": True, "removed_desktop_shortcut": str(desktop_lnk)}


def _ver_tuple(tag: str) -> tuple[int, ...]:
    nums = []
    for part in tag.lstrip("vV").split("."):
        try:
            nums.append(int(part))
        except ValueError:
            nums.append(0)
    return tuple(nums)


def check_github_update(repo: str = "the-real-elliot/lyra-ai-desktop") -> dict[str, Any]:
    """Query GitHub latest release cleanly without blocking offline launches."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        resp = httpx.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=8.0)
        if resp.status_code != 200:
            return {"ok": False, "current_version": APP_VERSION, "error": f"HTTP {resp.status_code}"}
        data = resp.json()
        tag = str(data.get("tag_name") or "").strip()
        assets = data.get("assets") or []
        setup_asset = next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None)
        dl_url = setup_asset.get("browser_download_url", "") if setup_asset else ""
        size_mb = round((setup_asset.get("size", 0) or 0) / (1024 * 1024), 1) if setup_asset else 0.0
        has_newer = bool(tag and _ver_tuple(tag) > _ver_tuple(APP_VERSION))
        return {
            "ok": True,
            "current_version": APP_VERSION,
            "latest_tag": tag,
            "latest_version": tag.lstrip("vV"),
            "update_available": has_newer,
            "download_url": dl_url,
            "setup_size_mb": size_mb,
            "release_url": data.get("html_url", f"https://github.com/{repo}/releases/latest"),
        }
    except Exception as exc:
        return {"ok": False, "current_version": APP_VERSION, "error": str(exc)}


def launch_github_updater(repo: str = "the-real-elliot/lyra-ai-desktop") -> dict[str, Any]:
    """Download latest secret-free LYRA_Setup.exe from GitHub and spawn detached in-place update."""
    import tempfile

    info = check_github_update(repo=repo)
    dl_url = str(info.get("download_url") or f"https://github.com/{repo}/releases/latest/download/LYRA_Setup.exe")
    tmp_exe = Path(tempfile.gettempdir()) / "LYRA_Setup_Update.exe"
    try:
        with httpx.stream("GET", dl_url, follow_redirects=True, timeout=httpx.Timeout(120.0, connect=15.0)) as r:
            r.raise_for_status()
            with tmp_exe.open("wb") as f:
                for chunk in r.iter_bytes(65536):
                    if chunk:
                        f.write(chunk)
        if not tmp_exe.exists() or tmp_exe.stat().st_size < 1_000_000:
            return {"ok": False, "error": "Downloaded setup.exe looks incomplete."}
        subprocess.Popen(
            [str(tmp_exe)],
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        return {
            "ok": True,
            "installer_path": str(tmp_exe),
            "bytes": tmp_exe.stat().st_size,
            "target_tag": info.get("latest_tag") or "latest",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


DESKTOP_PORT = int(os.getenv("AGENT_PORT", "8765"))
SERVER_PORT = int(os.getenv("AGENT_SERVER_PORT", "8766"))


def _is_local_port_open(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.35)
        return s.connect_ex(("127.0.0.1", port)) == 0


def get_runtime_status(request_port: int | None = None) -> dict[str, Any]:
    """Report independent running status for Desktop App (:8765) vs Localhost Server (:8766)."""
    env_mode = (os.getenv("LYRA_RUNTIME_MODE") or "").strip().lower()
    env_port_raw = (os.getenv("LYRA_RUNTIME_PORT") or "").strip()
    current_port = request_port or (int(env_port_raw) if env_port_raw.isdigit() else DESKTOP_PORT)
    current_mode = env_mode if env_mode in ("desktop", "server") else ("server" if current_port == SERVER_PORT else "desktop")
    return {
        "ok": True,
        "current_mode": current_mode,
        "current_port": current_port,
        "desktop": {
            "port": DESKTOP_PORT,
            "running": _is_local_port_open(DESKTOP_PORT),
            "url": f"http://127.0.0.1:{DESKTOP_PORT}",
        },
        "server": {
            "port": SERVER_PORT,
            "running": _is_local_port_open(SERVER_PORT),
            "url": f"http://127.0.0.1:{SERVER_PORT}",
        },
    }


def _resolve_variant_command(variant: str) -> tuple[list[str], str] | tuple[None, None]:
    import sys

    flag = "--server" if variant == "server" else "--desktop"
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return [str(exe), flag], str(exe.parent)

    pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    py = pyw if pyw.exists() else Path(sys.executable).resolve()
    launcher = BASE_DIR / "launch_desktop.py"
    if launcher.exists():
        return [str(py), str(launcher), flag], str(BASE_DIR)

    installed_exe = _default_install_dir() / "Lyra.exe"
    if installed_exe.exists():
        return [str(installed_exe), flag], str(installed_exe.parent)
    return None, None


def _open_server_browser(url: str) -> None:
    for cand in (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ):
        try:
            if cand.exists():
                subprocess.Popen([str(cand), url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_win_no_window())
                return
        except Exception:
            pass
    import webbrowser

    webbrowser.open(url)


def toggle_runtime_variant(variant: str, action: str = "toggle", request_port: int | None = None) -> dict[str, Any]:
    """Start, stop, open, or toggle Desktop App (:8765) vs Localhost Server (:8766) independently."""
    v = (variant or "").strip().lower()
    act = (action or "toggle").strip().lower()
    if v not in ("desktop", "server"):
        return {"ok": False, "error": "Variant must be 'desktop' or 'server'."}
    if act not in ("toggle", "start", "stop", "open"):
        return {"ok": False, "error": "Action must be toggle, start, stop, or open."}

    target_port = SERVER_PORT if v == "server" else DESKTOP_PORT
    st = get_runtime_status(request_port=request_port)
    running = st[v]["running"]
    want_stop = act == "stop" or (act == "toggle" and running)

    if want_stop:
        if target_port == st["current_port"] and running:
            return {
                "ok": True,
                "variant": v,
                "action": "stopping",
                "self_shutdown": True,
                **st,
            }
        ps = (
            f"Get-NetTCPConnection -LocalPort {target_port} -State Listen -ErrorAction SilentlyContinue "
            "| ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=8, creationflags=_win_no_window())
        return {
            "ok": True,
            "variant": v,
            "action": "stopped",
            "self_shutdown": False,
            **get_runtime_status(request_port=request_port),
        }

    if running:
        if v == "server":
            _open_server_browser(f"http://127.0.0.1:{target_port}/")
        return {
            "ok": True,
            "variant": v,
            "action": "already_running",
            "self_shutdown": False,
            **st,
        }

    cmd, cwd = _resolve_variant_command(v)
    if not cmd:
        return {"ok": False, "error": f"Could not find launcher for {v} variant."}

    creation = _win_no_window() | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creation)
    return {
        "ok": True,
        "variant": v,
        "action": "starting",
        "self_shutdown": False,
        **get_runtime_status(request_port=request_port),
    }
