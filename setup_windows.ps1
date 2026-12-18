# WarmLink AI - one-time local setup for Windows.
# Checks Python, creates the .venv folder if it is missing and installs requirements.txt.
# Safe to run again. Needs no AWS account and no API keys.
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Find-Python {
    $candidates = @(
        @{ Exe = "py";      Args = @("-3.12") },
        @{ Exe = "py";      Args = @("-3") },
        @{ Exe = "python";  Args = @() },
        @{ Exe = "python3"; Args = @() }
    )
    foreach ($c in $candidates) {
        if (-not (Get-Command $c.Exe -ErrorAction SilentlyContinue)) { continue }
        try {
            & $c.Exe @($c.Args) -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { return $c }
        } catch { }
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    Write-Host ""
    Write-Host "Python 3.10 or newer was not found." -ForegroundColor Red
    Write-Host "Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this again."
    exit 1
}
Write-Host ("Using: " + ((& $py.Exe @($py.Args) --version) | Out-String).Trim())

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Creating the virtual environment (.venv)..."
    & $py.Exe @($py.Args) -m venv .venv
    if ($LASTEXITCODE -ne 0) { Write-Host "Could not create the virtual environment." -ForegroundColor Red; exit 1 }
}

Write-Host "Installing requirements..."
& $venvPython -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "Installing requirements failed." -ForegroundColor Red; exit 1 }

Write-Host "Setup complete." -ForegroundColor Green
exit 0
