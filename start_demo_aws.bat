@echo off
rem WarmLink AI - Demo Mode with the SIMULATED relief board stored in Amazon DynamoDB, on http://localhost:8081
rem
rem   start_demo_aws.bat          uses AWS: your own AWS sign-in (aws login / SSO / AWS_PROFILE) and the stack from tools\deploy_aws_demo.py
rem   start_demo_aws.bat local    uses the official DynamoDB Local emulator in Docker (NOT the AWS cloud) - for rehearsal without an AWS account
rem   (the emulator keeps its data in memory: it survives restarts of the application, not of the Docker container)
rem   An optional second argument is the port:  start_demo_aws.bat local 9000
rem
rem Everything stored is SIMULATED demonstration data. Sign-in accounts and citizen reports stay in the local demo\ folder.
setlocal
cd /d "%~dp0"
set MODE=%~1
set PORT=8081
if not "%~2"=="" set PORT=%~2
if /I "%MODE%"=="local" ( set LOCAL=1 ) else ( set LOCAL= )
set OPEN=--open
if defined WARMLINK_NO_OPEN set OPEN=

if not exist ".venv\Scripts\python.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_windows.ps1"
    if errorlevel 1 ( echo Setup did not finish. See the message above. & pause & exit /b 1 )
)
".venv\Scripts\python.exe" -c "import boto3" 2>nul
if errorlevel 1 (
    echo Installing the AWS SDK for Python ^(boto3^) into .venv ...
    ".venv\Scripts\python.exe" -m pip install -r requirements-aws.txt
    if errorlevel 1 ( echo Could not install boto3. & pause & exit /b 1 )
)

set WARMLINK_AWS_ENABLE=yes
if not defined WARMLINK_AWS_REGION set WARMLINK_AWS_REGION=ap-south-1
if not defined WARMLINK_TABLE_PREFIX set WARMLINK_TABLE_PREFIX=warmlink-demo
if not defined WARMLINK_AUDIT_FUNCTION set WARMLINK_AUDIT_FUNCTION=warmlink-demo-audit

if defined LOCAL (
    set WARMLINK_DDB_ENDPOINT=http://127.0.0.1:8000
    set WARMLINK_AUDIT_FUNCTION=
    docker start warmlink-ddb-local >nul 2>&1
    if errorlevel 1 (
        echo Starting DynamoDB Local in Docker ...
        
        docker run -d --name warmlink-ddb-local -p 127.0.0.1:8000:8000 amazon/dynamodb-local:latest -jar DynamoDBLocal.jar -sharedDb -inMemory
        if errorlevel 1 ( echo Docker could not start DynamoDB Local. Is Docker Desktop running? & pause & exit /b 1 )
        timeout /t 4 >nul
    )
    echo.
    echo MODE: DynamoDB LOCAL EMULATOR ^(not the AWS cloud^)
) else (
    echo.
    echo MODE: AWS cloud, Region %WARMLINK_AWS_REGION%, table %WARMLINK_TABLE_PREFIX%-data
)
echo Starting WarmLink AI in DEMO MODE with the board in DynamoDB on http://localhost:%PORT%
echo Demo logins are in demo\credentials.txt. Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" -X utf8 run.py --demo --aws-board --port %PORT% %OPEN%
if errorlevel 1 pause
endlocal
