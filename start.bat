@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "URL=http://127.0.0.1:8766/"

echo =============================================
echo   Starting FreeLLMAPI + LYRA Localhost Server (:8766)
echo =============================================

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_env.ps1" -SkipGateway
if errorlevel 1 (
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_freellmapi.ps1"

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if not %errorlevel%==0 (
    echo [*] Starting LYRA Localhost Server on port 8766...
    start "LYRA Localhost Server :8766" /min cmd /c "cd /d ""%~dp0"" && set LYRA_RUNTIME_MODE=server && set LYRA_RUNTIME_PORT=8766 && ""%~dp0.venv\Scripts\python.exe"" -m uvicorn app.server:app --host 127.0.0.1 --port 8766"
) else (
    echo [OK] LYRA Localhost Server is already running on port 8766.
)

echo [*] Waiting for server...
powershell -NoProfile -Command "for ($i=0; $i -lt 20; $i++) { try { $r = Invoke-WebRequest -Uri '%URL%' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Milliseconds 500 }; exit 1"

echo [*] Opening Chrome / default browser at %URL%...
set "CHROME_EXE="
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"

if defined CHROME_EXE (
    start "" "%CHROME_EXE%" "%URL%"
) else (
    start "" "%URL%"
)

exit /b 0
