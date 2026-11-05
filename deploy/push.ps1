# Deploy from the Windows laptop to the VPS (run ONLY after the owner approves going live).
#   powershell -File deploy\push.ps1 -Server root@<vps-ip>
# 1. packages the committed code (git archive, so uncommitted/ignored files are never shipped)
# 2. builds a live .env from the local one (APP_ENV=live, DB_HOST=<vps public ip>) and copies it with 0600
# 3. runs deploy/setup_almalinux.sh on the server
param([Parameter(Mandatory = $true)][string]$Server)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$ip = $Server.Split("@")[-1]

git diff --quiet; if ($LASTEXITCODE -ne 0) { throw "Uncommitted changes - commit first." }
$tar = Join-Path $env:TEMP "paper-trading.tar"
git archive --format=tar -o $tar HEAD

$envLive = Join-Path $env:TEMP "paper-trading.env"
& .\.venv\Scripts\python.exe scripts\make_live_env.py $envLive $ip

scp -q $tar "${Server}:/tmp/paper-trading.tar"
scp -q $envLive "${Server}:/tmp/paper-trading.env"
Remove-Item $envLive
ssh $Server @"
set -e
mkdir -p /opt/paper-trading/app
tar -xf /tmp/paper-trading.tar -C /opt/paper-trading/app
install -m 600 /tmp/paper-trading.env /opt/paper-trading/app/.env
rm -f /tmp/paper-trading.tar /tmp/paper-trading.env
sed -i 's/\r$//' /opt/paper-trading/app/deploy/setup_almalinux.sh
bash /opt/paper-trading/app/deploy/setup_almalinux.sh
"@
Write-Host "Deployed. Health: ssh $Server 'sudo -u ptapp /opt/paper-trading/app/.venv/bin/pt job health'"
