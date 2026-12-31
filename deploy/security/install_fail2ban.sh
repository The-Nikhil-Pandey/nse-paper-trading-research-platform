#!/usr/bin/env bash
# fail2ban: ban brute-force sources for SSH and MariaDB via firewalld rich rules (per-port bans).
set -euo pipefail
dnf -y -q install fail2ban fail2ban-firewalld

# log to a file so the recidive jail can read past bans (package logrotate config covers it)
cat > /etc/fail2ban/fail2ban.d/10-logfile.local <<'EOF'
[Definition]
logtarget = /var/log/fail2ban.log
EOF
touch /var/log/fail2ban.log
restorecon -F /var/log/fail2ban.log 2>/dev/null || true

# OpenSSH >= 9.8 logs from the 'sshd-session' binary; make the sshd filter match it.
cat > /etc/fail2ban/filter.d/sshd.local <<'EOF'
[INCLUDES]
before = common.conf
[DEFAULT]
_daemon = sshd(?:-session)?
[Definition]
journalmatch = _SYSTEMD_UNIT=sshd.service
EOF

cat > /etc/fail2ban/jail.d/10-hardening.local <<'EOF'
# Managed by trade-automation/deploy/security/install_fail2ban.sh
[DEFAULT]
banaction = firewallcmd-rich-rules
banaction_allports = firewallcmd-rich-rules[actiontype=<allports>]
bantime = 1h
bantime.increment = true
bantime.factor = 2
bantime.maxtime = 1w
findtime = 10m
maxretry = 5
# never ban the server itself or its docker networks (local apps may reach MariaDB via the server address)
ignoreip = 127.0.0.1/8 ::1 __SERVER_IP__ 172.16.0.0/12

[sshd]
enabled = true
backend = systemd
mode = aggressive
port = ssh

[mysqld-auth]
enabled = true
backend = auto
port = 3306
logpath = /var/log/mariadb/mariadb.log
usedns = yes

# repeat offenders (3 bans in 1 day) are blocked on ALL ports for 1 week
[recidive]
enabled = true
logpath = /var/log/fail2ban.log
banaction = %(banaction_allports)s
bantime = 1w
findtime = 1d
maxretry = 3
EOF
SERVER_IP="${SERVER_IP:-$(ip -4 route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')}"
sed -i "s/__SERVER_IP__/$SERVER_IP/" /etc/fail2ban/jail.d/10-hardening.local

fail2ban-client -t
systemctl enable --now fail2ban
systemctl restart fail2ban
sleep 8
fail2ban-client status
for j in sshd mysqld-auth recidive; do echo "--- $j"; fail2ban-client status "$j" | sed -n '2,10p'; done
