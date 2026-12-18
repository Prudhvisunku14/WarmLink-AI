@echo off
rem WarmLink AI - Demo Mode on http://localhost:8081  (or the port you pass as the first argument)
rem Real public shelter data plus SIMULATED relief operations, stored separately in the demo folder.
rem First start: checks Python, creates .venv, builds the demonstration data and local demo logins.
rem Optional: start_demo.bat 9000 uses another port. Set WARMLINK_NO_OPEN=1 to skip opening the browser.
setlocal
cd /d "%~dp0"
set PORT=8081
if not "%~1"=="" set PORT=%~1
set OPEN=--open
if defined WARMLINK_NO_OPEN set OPEN=

if not exist ".venv\Scripts\python.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_windows.ps1"
    if errorlevel 1 (
        echo.
        echo Setup did not finish. See the message above.
        pause
        exit /b 1
    )
)

echo.
echo Starting WarmLink AI in DEMO MODE on http://localhost:%PORT%
echo Demo logins are written to  demo\credentials.txt  on the first start (local to this computer).
echo Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" -X utf8 run.py --demo --port %PORT% %OPEN%
if errorlevel 1 pause
endlocal
