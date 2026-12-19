<#
    Script  : restart.ps1
    Author  : OSFS contributors
    Purpose : Restart OSFS after changing app.py or config.env
    Usage   : powershell -ExecutionPolicy Bypass -File .\restart.ps1
    Notes   : Stops whatever listens on the OSFS port, then starts the autostart task again
              (or start.ps1 in a console window if the autostart task is not installed).
#>
$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot
$TaskName = 'OSFS - OSRS GE Flip Scanner'

$Port = 8080
$cfg  = Join-Path -Path $PSScriptRoot -ChildPath 'config.env'
if (Test-Path -Path $cfg) {
    $line = Get-Content -Path $cfg | Where-Object { $_ -match '^\s*PORT\s*=' } | Select-Object -First 1
    if ($line) { $Port = [int](($line -split '=', 2)[1].Trim()) }
}

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

$pids = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
foreach ($procId in $pids) {
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($p) {
        Write-Host "Stopping $($p.ProcessName) (PID $procId) on port $Port"
        # .venv launcher (python/pythonw) is the parent of the real interpreter: stop both
        $parent = (Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $procId").ParentProcessId
        Stop-Process -Id $procId -Force
        $pp = Get-Process -Id $parent -ErrorAction SilentlyContinue
        if ($pp -and $pp.ProcessName -match '^(python|pythonw)$') { Stop-Process -Id $parent -Force -ErrorAction SilentlyContinue }
    }
}
Start-Sleep -Seconds 2

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Restarted via scheduled task '$TaskName' (no window)."
} else {
    Start-Process -FilePath (Join-Path -Path $env:SystemRoot -ChildPath 'System32\WindowsPowerShell\v1.0\powershell.exe') `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path -Path $PSScriptRoot -ChildPath 'start.ps1')`"" `
        -WorkingDirectory $PSScriptRoot
    Write-Host 'Autostart task not installed: started start.ps1 in a new window.'
}
Write-Host "Open http://localhost:$Port in a few seconds."
