# Deploy from the Windows laptop to the VPS (run ONLY after the owner approves going live).
#   powershell -File deploy\push.ps1 -Server root@<vps-ip> [-WaitSeconds 900]
# 1. refuses a dirty tree; packages the committed code (git archive: uncommitted/ignored files are never shipped)
# 2. builds a live .env from the local one (APP_ENV=live, DB_HOST=<vps public ip>) and copies it with 0600
# 3. quiesces ONLY this app (stops pt-* timers, waits for running pt-job@ units - never kills them, stops feed/api)
# 4. backs up the current code, removes files deleted from the repo, extracts, records the commit
# 5. runs deploy/setup_almalinux.sh (fresh DB dump before migrations, then units/timers restart)
# Every native command (git, python, scp, ssh) is checked; any failure stops the deployment with timers left stopped
# after step 3 (fail closed) - investigate, then re-run.
param([Parameter(Mandatory = $true)][string]$Server, [int]$WaitSeconds = 900)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$ip = $Server.Split("@")[-1]

function Invoke-Native([string]$What, [scriptblock]$Command) {
    $out = & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
    $out
}

$dirty = Invoke-Native "git status" { git status --porcelain }
if ($dirty) { throw "Uncommitted or untracked changes - commit first.`n$($dirty -join "`n")" }
$commit = (Invoke-Native "git rev-parse" { git rev-parse HEAD }).Trim()
$tar = Join-Path $env:TEMP "paper-trading.tar"
$envLive = Join-Path $env:TEMP "paper-trading.env"
$quiesce = Join-Path $env:TEMP "paper-trading-quiesce.sh"
try {
    Invoke-Native "git archive" { git archive --format=tar -o $tar HEAD } | Out-Null
    Invoke-Native "make_live_env" { & .\.venv\Scripts\python.exe scripts\make_live_env.py $envLive $ip } | Out-Null
    $script = Invoke-Native "git show quiesce.sh" { git show "HEAD:deploy/quiesce.sh" }
    [IO.File]::WriteAllText($quiesce, ($script -join "`n") + "`n")

    Invoke-Native "scp code" { scp -q $tar "${Server}:/tmp/paper-trading.tar" }
    Invoke-Native "scp env" { scp -q $envLive "${Server}:/tmp/paper-trading.env" }
    Invoke-Native "scp quiesce" { scp -q $quiesce "${Server}:/tmp/paper-trading-quiesce.sh" }

    $remote = @"
set -euo pipefail
export LC_ALL=C
APP=/opt/paper-trading/app
trap 'rm -f /tmp/paper-trading.tar /tmp/paper-trading.env /tmp/paper-trading-quiesce.sh /tmp/paper-trading.manifest' EXIT
WAIT_SECONDS=$WaitSeconds bash /tmp/paper-trading-quiesce.sh
mkdir -p "`$APP" /var/backups/paper-trading
if [ -f "`$APP/pyproject.toml" ]; then
  old=`$(cat "`$APP/.deploy-commit" 2>/dev/null || echo unknown)
  backup=/var/backups/paper-trading/code_`$(date +%Y%m%d_%H%M%S)_`${old:0:12}.tar.gz
  (umask 077; tar -czf "`$backup" -C "`$APP" --exclude=./.venv --exclude=./.cache --exclude=./logs --exclude=./.env --exclude='__pycache__' .)
  echo "previous code backed up: `$backup"
fi
tar -tf /tmp/paper-trading.tar | grep -v '/`$' | sort > /tmp/paper-trading.manifest
if [ -f "`$APP/.deploy-manifest" ]; then
  stale=`$(comm -23 <(sort "`$APP/.deploy-manifest") /tmp/paper-trading.manifest)
else
  stale=`$(cd "`$APP" 2>/dev/null && { find src/pt -name '*.py' 2>/dev/null; find dashboard/dist -type f 2>/dev/null; } | sort | comm -23 - /tmp/paper-trading.manifest || true)
fi
while IFS= read -r f; do
  [ -z "`$f" ] && continue
  case "`$f" in /*|*..*) echo "refusing unsafe path `$f"; exit 1;; esac
  rm -f -- "`$APP/`$f"
  echo "removed stale `$f"
done <<< "`$stale"
tar -xf /tmp/paper-trading.tar -C "`$APP"
cp /tmp/paper-trading.manifest "`$APP/.deploy-manifest"
echo "$commit" > "`$APP/.deploy-commit"
install -m 600 /tmp/paper-trading.env "`$APP/.env"
bash "`$APP/deploy/setup_almalinux.sh"
echo "deployed commit $commit"
"@
    $remote = ($remote -replace "`r", "") + "`n"
    # Windows PowerShell pipes append CRLF; strip CR on the server so bash never sees a stray `r line.
    Invoke-Native "remote deploy" { $remote | ssh -o BatchMode=yes $Server "tr -d '\r' | bash -s" }
}
finally {
    Remove-Item -Force -ErrorAction SilentlyContinue $envLive, $tar, $quiesce
}
Write-Host "Deployed $commit. Verify: ssh $Server 'bash /opt/paper-trading/app/deploy/verify_vps.sh'"
