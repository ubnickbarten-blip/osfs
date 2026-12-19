<#
    Script  : install-autostart.ps1
    Author  : OSFS contributors
    Purpose : Register (or remove) a Task Scheduler task that starts OSFS at Windows logon
              WITHOUT any window: the task runs pythonw.exe (Python without a console) directly.
    Usage   : powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1            (install + start now)
              powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1 -Remove    (uninstall)
    Notes   : Runs as the current user, only when logged on. No admin rights needed.
              Settings: config.env. Log: data\osfs.log. Re-run this script after changing PORT.
#>
param(
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot
$TaskName = 'OSFS - OSRS GE Flip Scanner'

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed existing scheduled task '$TaskName'."
}
if ($Remove) { return }

# make sure .venv + requirements exist (no server start)
& (Join-Path -Path $env:SystemRoot -ChildPath 'System32\WindowsPowerShell\v1.0\powershell.exe') `
    -NoProfile -ExecutionPolicy Bypass -File (Join-Path -Path $PSScriptRoot -ChildPath 'start.ps1') -SetupOnly
if ($LASTEXITCODE -ne 0) { throw 'Setup failed, see data\start.log' }

$pythonw = Join-Path -Path $PSScriptRoot -ChildPath '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -Path $pythonw)) { throw "pythonw.exe not found: $pythonw" }

# port from config.env
$Port = 8080
$cfg  = Join-Path -Path $PSScriptRoot -ChildPath 'config.env'
if (Test-Path -Path $cfg) {
    $line = Get-Content -Path $cfg | Where-Object { $_ -match '^\s*PORT\s*=' } | Select-Object -First 1
    if ($line) { $Port = [int](($line -split '=', 2)[1].Trim()) }
}

$userId    = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name   # local, AD and Entra (AzureAD\...) accounts
$action    = New-ScheduledTaskAction -Execute $pythonw `
               -Argument "`"$(Join-Path -Path $PSScriptRoot -ChildPath 'serve.py')`"" `
               -WorkingDirectory $PSScriptRoot
$trigger   = New-ScheduledTaskTrigger -AtLogOn -User $userId
$trigger.Delay = 'PT30S'   # give the network 30 seconds after logon
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
               -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
               -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Starts the OSFS web app (http://localhost:$Port) at logon, no window" -Force | Out-Null
Write-Host "Registered scheduled task '$TaskName' (runs pythonw.exe, no window)."

# stop a manually started instance on the same port, then start the task
$pids = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
foreach ($procId in $pids) { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue }

Start-ScheduledTask -TaskName $TaskName
Write-Host "Started. Open http://localhost:$Port in ~10-30 seconds. Log: data\osfs.log"
