#!/usr/bin/env bash
# Read-only intrusion check for a suspicious login. Usage: bash -s <ip> <date>
IP=${1:-122.161.174.122}; DAY=${2:-2026-10-30}
echo "== how did $IP authenticate (journal)"
journalctl -u sshd --since "$DAY" --until "$(date -d "$DAY +1 day" +%F)" 2>/dev/null | grep -E "Accepted|$IP" | head -20
echo "== journal retention starts at"
journalctl --list-boots 2>/dev/null | head -3
echo "== all distinct IPs with successful logins (wtmp)"
last -i 2>/dev/null | awk '$3 ~ /^[0-9]/ {print $3}' | sort | uniq -c | sort -rn
echo "== authorized_keys mtime"
stat -c '%y %n' /root/.ssh/authorized_keys /root/.ssh 2>/dev/null
echo "== root bash_history mtime and size"
stat -c '%y %s bytes' /root/.bash_history 2>/dev/null
echo "== users / groups changed recently"
stat -c '%y %n' /etc/passwd /etc/shadow /etc/group /etc/sudoers 2>/dev/null
ls -la /etc/sudoers.d 2>/dev/null
echo "== crontabs"
ls -la /var/spool/cron/ 2>/dev/null; for f in /var/spool/cron/*; do echo "--- $f"; cat "$f"; done 2>/dev/null
ls -la /etc/cron.d 2>/dev/null
echo "== systemd units created/modified since 2026-10-25"
find /etc/systemd/system -newermt 2026-10-25 -type f 2>/dev/null
echo "== files modified in /etc /root /usr/local/bin between 2026-10-30 and 2026-10-31"
find /etc /root /usr/local/bin /usr/bin -xdev -newermt "$DAY" ! -newermt "$(date -d "$DAY +1 day" +%F)" -type f 2>/dev/null | grep -v '/root/.cache' | head -50
echo "== processes with outbound connections"
ss -tnp state established 2>/dev/null | awk 'NR>1 {print $4" -> "$5" "$6}' | grep -v ':22 ' | head -30
echo "== top cpu processes"
ps -eo pid,user,pcpu,etime,comm --sort=-pcpu | head -10
echo "== bash_history lines around that time are not timestamped; last 40 commands:"
tail -n 40 /root/.bash_history 2>/dev/null
