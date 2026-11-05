#!/usr/bin/env bash
# Read-only: map heavy processes to app folder, port, pm2 name / systemd unit.
for pid in $(ps -eo pid,rss --sort=-rss --no-headers | head -18 | awk '{print $1}'); do
  rss=$(ps -o rss= -p "$pid" | awk '{printf "%.0f", $1/1024}')
  cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null)
  ports=$(ss -tlnp 2>/dev/null | grep "pid=$pid," | awk '{print $4}' | sed 's/.*://' | sort -u | tr '\n' ',')
  unit=$(cat /proc/$pid/cgroup 2>/dev/null | sed 's#.*/##' | head -1)
  pm2=$(cat /proc/$pid/environ 2>/dev/null | tr '\0' '\n' | grep -E '^(name|pm_id)=' | tr '\n' ' ')
  printf "%6s MB  pid=%-8s port=%-12s cwd=%-45s %s %s\n" "$rss" "$pid" "${ports:-?}" "${cwd:-?}" "$unit" "$pm2"
done
echo "== pm2 list"
pm2 ls 2>/dev/null | sed 's/\x1b\[[0-9;]*m//g'
echo "== nginx sites (domain -> upstream port)"
grep -RhoE 'server_name [^;]+|proxy_pass [^;]+' /etc/nginx/conf.d /etc/nginx/sites-enabled 2>/dev/null | paste - - | head -30
