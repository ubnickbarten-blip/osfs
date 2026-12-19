<#
    Script  : deploy-oracle.ps1
    Author  : OSFS contributors
    Purpose : Copy OSFS to a Linux server (Oracle Cloud Always Free, Ubuntu) and install/update it there
              as a background service reachable via Tailscale. Windows PowerShell 5.1, built-in OpenSSH.
    Usage   : First time : powershell -ExecutionPolicy Bypass -File .\deploy-oracle.ps1 -Ip 1.2.3.4 -KeyPath C:\Keys\oracle.key -TailscaleAuthKey tskey-auth-XXXX
              Updates    : powershell -ExecutionPolicy Bypass -File .\deploy-oracle.ps1 -Ip 1.2.3.4 -KeyPath C:\Keys\oracle.key
    Notes   : Uses config.env from this folder (User-Agent, POOL_SIZE, ...).
#>
param(
    [Parameter(Mandatory = $true)][string]$Ip,
    [Parameter(Mandatory = $true)][string]$KeyPath,
    [string]$TailscaleAuthKey = '',
    [string]$User = 'ubuntu'
)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

if (-not (Get-Command -Name ssh.exe -ErrorAction SilentlyContinue)) {
    throw 'OpenSSH client not found. Install it: Settings > System > Optional features > OpenSSH Client.'
}
if (-not (Test-Path -Path $KeyPath)) { throw "SSH key not found: $KeyPath" }

# OpenSSH refuses private keys that other users can read: restrict to the current user
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls.exe $KeyPath /inheritance:r /grant:r "$($me):(R)" | Out-Null

$target  = "$User@$Ip"
$sshOpts = @('-i', $KeyPath, '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=20')

Write-Host "==> Preparing upload folder on $target"
& ssh.exe @sshOpts $target 'rm -rf ~/osfs-upload && mkdir -p ~/osfs-upload/static'
if ($LASTEXITCODE -ne 0) { throw 'SSH connection failed (check IP, key and that port 22 is open).' }

Write-Host '==> Copying files'
$files = @('app.py', 'serve.py', 'requirements.txt', 'config.env', 'deploy\setup-linux.sh')
foreach ($f in $files) {
    & scp.exe @sshOpts $f "$($target):~/osfs-upload/"
    if ($LASTEXITCODE -ne 0) { throw "Copy failed: $f" }
}
& scp.exe @sshOpts 'static\index.html' 'static\chart.umd.min.js' "$($target):~/osfs-upload/static/"
if ($LASTEXITCODE -ne 0) { throw 'Copy failed: static files' }

Write-Host '==> Installing / updating on the server (first run takes a few minutes)'
$remote = "sed -i 's/\r$//' ~/osfs-upload/setup-linux.sh && sudo bash ~/osfs-upload/setup-linux.sh '$TailscaleAuthKey'"
& ssh.exe @sshOpts $target $remote
if ($LASTEXITCODE -ne 0) { throw 'Remote setup failed - see the output above.' }

Write-Host ''
Write-Host 'Done. With Tailscale on, open http://osfs:8080 on your phone or PC.'
