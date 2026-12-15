@echo off
cd /d "%~dp0"
echo =============================================
echo   Building Standalone Lyra.exe (PyInstaller)
echo =============================================

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_env.ps1" -SkipGateway
if errorlevel 1 exit /b 1

".venv\Scripts\python.exe" -m PyInstaller ^
  --noconfirm ^
  --onefile ^
  --windowed ^
  --name "Lyra" ^
  --add-data "web;web" ^
  --add-data "setup_freellmapi.ps1;." ^
  --hidden-import "uvicorn.logging" ^
  --hidden-import "uvicorn.loops.auto" ^
  --hidden-import "uvicorn.protocols.http.auto" ^
  --hidden-import "uvicorn.protocols.websockets.auto" ^
  --hidden-import "uvicorn.lifespan.on" ^
  --hidden-import "webview.platforms.edgechromium" ^
  --hidden-import "pythonnet" ^
  --hidden-import "clr" ^
  --hidden-import "edge_tts" ^
  --hidden-import "aiohttp" ^
  --hidden-import "playwright" ^
  --hidden-import "playwright.sync_api" ^
  launch_desktop.py

if %errorlevel%==0 (
    echo.
    echo [OK] Standalone executable built at:
    echo      %~dp0dist\Lyra.exe
) else (
    echo [ERR] Build failed.
    exit /b 1
)
