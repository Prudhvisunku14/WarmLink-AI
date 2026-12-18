@echo off
rem WarmLink AI - Live Mode on http://localhost:8080  (or the port you pass as the first argument)
rem Live Mode starts with an empty operations board and no accounts. It never contains demonstration data.
rem Optional: start_live.bat 9000 uses another port. Set WARMLINK_NO_OPEN=1 to skip opening the browser.
setlocal
cd /d "%~dp0"
set PORT=8080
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

if not exist "auth.sqlite" (
    echo.
    echo No accounts exist yet. Create the first Duty Officer now ^(the password is typed, not echoed^):
    echo.
    ".venv\Scripts\python.exe" -X utf8 manage.py create-officer
)

echo.
echo Starting WarmLink AI in LIVE MODE on http://localhost:%PORT%
echo Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" -X utf8 run.py --port %PORT% %OPEN%
if errorlevel 1 pause
endlocal
