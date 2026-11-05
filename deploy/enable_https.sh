#!/usr/bin/env bash
# Hourly until done: when DOMAIN resolves to this server, obtain a free Let's Encrypt certificate for the
# dashboard, then disable this timer. Safe to run repeatedly.
set -uo pipefail
DOMAIN=${DOMAIN:-trade.nikhil-pandey.in}
MYIP=$(curl -s4 --max-time 10 https://api.ipify.org || true)
DNSIP=$(dig +short "$DOMAIN" @1.1.1.1 2>/dev/null | tail -1)
[ -z "$DNSIP" ] && DNSIP=$(getent ahostsv4 "$DOMAIN" | awk '{print $1; exit}')
if [ -z "$MYIP" ] || [ "$MYIP" != "$DNSIP" ]; then
  echo "DNS for $DOMAIN not ready ($DNSIP vs $MYIP); will retry"; exit 0
fi
if [ -d "/etc/letsencrypt/live/$DOMAIN" ]; then
  echo "certificate already present"; systemctl disable --now pt-https.timer; exit 0
fi
command -v certbot >/dev/null || dnf -y -q install certbot python3-certbot-nginx
if certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect; then
  systemctl reload nginx
  cd /opt/paper-trading/app && sudo -u ptapp .venv/bin/python -c \
    "from pt.alerts.notify import send; send('Dashboard HTTPS is live', 'https://$DOMAIN')" || true
  systemctl disable --now pt-https.timer
fi
