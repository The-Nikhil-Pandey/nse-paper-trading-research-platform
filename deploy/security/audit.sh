#!/usr/bin/env bash
# Read-only security audit of the VPS. Changes nothing.
echo "== connecting client: ${SSH_CLIENT%% *}"
echo "== authorized_keys (root)"
if [ -f /root/.ssh/authorized_keys ]; then
  n=0
  while IFS= read -r line; do
    n=$((n+1))
    [ -z "$line" ] && continue
    case "$line" in \#*) echo "  line $n: comment"; continue;; esac
    fp=$(echo "$line" | ssh-keygen -lf - 2>/dev/null || echo "unparseable")
    echo "  line $n: $fp"
  done < /root/.ssh/authorized_keys
else
  echo "  (none)"
fi
echo "== other users with login shells / keys"
awk -F: '$7 !~ /(nologin|false|sync|shutdown|halt)$/ {print "  "$1" uid="$3" shell="$7" home="$6}' /etc/passwd
for h in /home/*; do [ -f "$h/.ssh/authorized_keys" ] && echo "  keys in $h: $(grep -cv '^\s*$' "$h/.ssh/authorized_keys")"; done
echo "== effective sshd settings"
sshd -T 2>/dev/null | grep -Ei '^(port|permitrootlogin|passwordauthentication|pubkeyauthentication|kbdinteractiveauthentication|challengeresponseauthentication|authenticationmethods|maxauthtries|allowusers|usepam) '
echo "== sshd_config.d"
ls -1 /etc/ssh/sshd_config.d/ 2>/dev/null
echo "== firewall"
systemctl is-active firewalld 2>/dev/null; firewall-cmd --list-all 2>/dev/null
echo "== fail2ban"
rpm -q fail2ban 2>/dev/null; systemctl is-active fail2ban 2>/dev/null
echo "== listening TCP ports"
ss -tlnp | awk 'NR>1 {print "  "$4" "$6}'
echo "== failed ssh logins in last 24h"
journalctl -u sshd --since "24 hours ago" 2>/dev/null | grep -ciE 'failed|invalid user'
echo "== top attacking IPs (24h)"
journalctl -u sshd --since "24 hours ago" 2>/dev/null | grep -oE 'from [0-9.]+' | sort | uniq -c | sort -rn | head -5
echo "== successful logins (last 10)"
last -n 10 -i 2>/dev/null | head -12
echo "== mysql users able to connect remotely"
mysql -N -e "SELECT user,host FROM mysql.user WHERE host NOT IN ('localhost','127.0.0.1','::1')" 2>/dev/null || echo "  (mysql cli needs credentials)"
echo "== epel"
rpm -q epel-release 2>/dev/null
