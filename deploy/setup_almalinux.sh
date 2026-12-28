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

bash "$APP/deploy/quiesce.sh"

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

# Fresh database dump before migrations, then migrations + calendar (uses the limited app user from .env)
sudo -u ptapp bash -c "cd $APP && .venv/bin/pt job backup --force"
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
install -m 644 "$APP/deploy/systemd/pt-api.service" /etc/systemd/system/
install -m 644 "$APP/deploy/systemd/pt-feed.service" /etc/systemd/system/
install -m 644 "$APP/deploy/systemd/pt-fno-feed.service" /etc/systemd/system/
for unit in intraday health fno-scan; do
  install -d -m 755 "/etc/systemd/system/pt-job@$unit.service.d"
  install -m 644 "$APP/deploy/systemd/pt-job@$unit.service.d/override.conf" "/etc/systemd/system/pt-job@$unit.service.d/"
done
systemctl daemon-reload
systemctl reset-failed 'pt-job@*' 'pt-feed.service' 'pt-fno-feed.service' 2>/dev/null || true
for t in premarket open intraday postmarket backup health fno-scan; do systemctl enable --now "pt-$t.timer"; done
systemctl enable --now pt-feed.service
systemctl restart pt-feed.service
systemctl enable --now pt-fno-feed.service
systemctl restart pt-fno-feed.service
systemctl enable --now pt-api.service
systemctl restart pt-api.service

# Dashboard: nginx reverse proxy + free Let's Encrypt certificate (only if DOMAIN resolves to this server)
DOMAIN=${DOMAIN:-trade.nikhil-pandey.in}
if [ -d /etc/nginx/conf.d ]; then
  install -m 644 "$APP/deploy/nginx/$DOMAIN.conf" "/etc/nginx/conf.d/$DOMAIN.conf"
  nginx -t && systemctl reload nginx
  MYIP=$(curl -s4 https://api.ipify.org || true)
  DNSIP=$(getent ahostsv4 "$DOMAIN" | awk '{print $1; exit}')
  if [ -n "$MYIP" ] && [ "$MYIP" = "$DNSIP" ]; then
    command -v certbot >/dev/null || dnf -y -q install certbot python3-certbot-nginx
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect || \
      echo "certbot failed - dashboard is on http only until fixed"
  else
    echo "DNS for $DOMAIN does not point to this server yet ($DNSIP vs $MYIP): add an A record."
    echo "pt-https.timer will obtain the certificate automatically within 15 minutes of DNS being ready."
    install -m 644 "$APP/deploy/systemd/pt-https.service" "$APP/deploy/systemd/pt-https.timer" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now pt-https.timer
  fi
fi

# Logs: the app rotates its own JSON log (10 MB x 10 files) in /var/log/paper-trading; stdout goes to journald.

echo "== timers"; systemctl list-timers 'pt-*' --no-pager
echo "Setup complete. Test: sudo -u ptapp $APP/.venv/bin/pt job health"
