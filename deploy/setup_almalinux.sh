#!/usr/bin/env bash
# One-time / idempotent server setup for the paper trading system on AlmaLinux (run as root).
# Expects the code already copied to /opt/paper-trading/app (see deploy/push.ps1) including a .env with
# APP_ENV=live and DB_HOST=127.0.0.1. Does NOT touch any other app, database or service on the server.
set -euo pipefail

BASE=/opt/paper-trading
APP=$BASE/app
LOGS=/var/log/paper-trading
BACKUPS=/var/backups/paper-trading
PY=${PY:-python3.12}

id ptapp &>/dev/null || useradd --system --home-dir "$BASE" --shell /sbin/nologin ptapp
mkdir -p "$APP" "$LOGS" "$BACKUPS"
test -f "$APP/pyproject.toml" || { echo "code not found in $APP"; exit 1; }
test -f "$APP/.env" || { echo "$APP/.env missing (copy it first)"; exit 1; }
grep -q '^APP_ENV=live' "$APP/.env" || { echo ".env must contain APP_ENV=live"; exit 1; }
grep -q '^LIVE_TRADING_ENABLED=false' "$APP/.env" || { echo ".env must contain LIVE_TRADING_ENABLED=false"; exit 1; }
chown -R ptapp:ptapp "$BASE" "$LOGS" "$BACKUPS"
chmod 600 "$APP/.env"

# Python venv (python3.12 ships with AlmaLinux 10)
if [ ! -x "$APP/.venv/bin/python" ]; then
  sudo -u ptapp "$PY" -m venv "$APP/.venv"
fi
sudo -u ptapp "$APP/.venv/bin/pip" install -q --upgrade pip
sudo -u ptapp "$APP/.venv/bin/pip" install -q -r "$APP/requirements.lock"
sudo -u ptapp "$APP/.venv/bin/pip" install -q -e "$APP" --no-deps

# Database migrations + calendar (uses the limited app user from .env)
sudo -u ptapp bash -c "cd $APP && .venv/bin/pt db upgrade && .venv/bin/pt db check && .venv/bin/pt data calendar"

# systemd units + timers
install -m 644 "$APP/deploy/systemd/pt-job@.service" /etc/systemd/system/
install -m 644 "$APP/deploy/systemd/pt-failure-alert@.service" /etc/systemd/system/
while IFS='|' read -r name cal persist; do
  name=$(echo "$name" | xargs); cal=$(echo "$cal" | xargs); persist=$(echo "$persist" | xargs)
  [[ -z "$name" || "$name" == \#* ]] && continue
  cat > "/etc/systemd/system/pt-$name.timer" <<EOF
[Unit]
Description=Paper trading timer: $name

[Timer]
OnCalendar=$cal
Persistent=$persist
AccuracySec=30s
Unit=pt-job@$name.service

[Install]
WantedBy=timers.target
EOF
done < "$APP/deploy/systemd/timers.txt"
systemctl daemon-reload
for t in premarket open intraday postmarket backup health; do systemctl enable --now "pt-$t.timer"; done

# Logs: the app rotates its own JSON log (10 MB x 10 files) in /var/log/paper-trading; stdout goes to journald.

echo "== timers"; systemctl list-timers 'pt-*' --no-pager
echo "Setup complete. Test: sudo -u ptapp $APP/.venv/bin/pt job health"
