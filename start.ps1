<#
    Script  : start.ps1
    Author  : OSFS contributors
    Purpose : Set up and start OSFS (OSRS GE Flip Scanner) in a console window - Windows PowerShell 5.1
              Settings live in config.env. For hidden autostart use install-autostart.ps1.
    Usage   : powershell -ExecutionPolicy Bypass -File .\start.ps1             (run in this window)
              powershell -ExecutionPolicy Bypass -File .\start.ps1 -Reload     (auto-restart when app.py changes)
              powershell -ExecutionPolicy Bypass -File .\start.ps1 -SetupOnly  (create .venv / install requirements, then exit)
    Log     : .\data\start.log
#>
param(
    [switch]$Reload,
    [switch]$SetupOnly
)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

$dataDir = Join-Path -Path $PSScriptRoot -ChildPath 'data'
if (-not (Test-Path -Path $dataDir)) { New-Item -Path $dataDir -ItemType Directory | Out-Null }
Start-Transcript -Path (Join-Path -Path $dataDir -ChildPath 'start.log') -Append | Out-Null

try {
    # --- read PORT from config.env (app.py reads the rest itself) ---------------------------
    $Port = 8080
    $cfg  = Join-Path -Path $PSScriptRoot -ChildPath 'config.env'
    if (Test-Path -Path $cfg) {
        $line = Get-Content -Path $cfg | Where-Object { $_ -match '^\s*PORT\s*=' } | Select-Object -First 1
        if ($line) { $Port = [int](($line -split '=', 2)[1].Trim()) }
    }

    # --- python + venv ------------------------------------------------------------------------
    $python = Get-Command -Name py -ErrorAction SilentlyContinue
    if ($python) { $py = 'py'; $pyArgs = @('-3') } else {
        $python = Get-Command -Name python -ErrorAction SilentlyContinue
        if (-not $python) { throw 'Python 3.10+ not found. Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH").' }
        $py = 'python'; $pyArgs = @()
    }

    $venvPy = Join-Path -Path $PSScriptRoot -ChildPath '.venv\Scripts\python.exe'
    if (-not (Test-Path -Path $venvPy)) {
        Write-Host 'Creating virtual environment...'
        & $py @pyArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Creating .venv failed' }
    }

    # only (re)install requirements when requirements.txt changed
    $reqHash   = (Get-FileHash -Path '.\requirements.txt' -Algorithm SHA256).Hash
    $stampFile = Join-Path -Path $PSScriptRoot -ChildPath '.venv\requirements.sha256'
    $oldHash   = ''
    if (Test-Path -Path $stampFile) { $oldHash = [string](Get-Content -Path $stampFile -Raw) }
    if ($oldHash.Trim() -ne $reqHash) {
        Write-Host 'Installing / updating requirements...'
        & $venvPy -m pip install --quiet --upgrade pip
        & $venvPy -m pip install --quiet -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
        Set-Content -Path $stampFile -Value $reqHash
    }

    if ($SetupOnly) { Write-Host 'Setup complete.'; return }

    $uvArgs = @('-m', 'uvicorn', 'app:app', '--host', '0.0.0.0', '--port', "$Port")
    if ($Reload) { $uvArgs += @('--reload', '--reload-include', '*.py') }

    Write-Host "$(Get-Date -Format s) Starting OSFS on http://localhost:$Port (reload: $Reload)"
    & $venvPy @uvArgs
}
finally {
    Stop-Transcript | Out-Null
}
