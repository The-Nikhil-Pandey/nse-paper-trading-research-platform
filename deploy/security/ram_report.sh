#!/usr/bin/env bash
# Read-only: who uses RAM. Groups processes by service / container / pm2 app. Changes nothing.
echo "== memory"; free -m | head -2
echo "== top processes by RSS (MB)"
ps -eo pid,user,rss,etime,args --sort=-rss | head -25 | awk 'NR==1{print; next}{printf "%-8s %-10s %7.0f MB  %-12s %s\n",$1,$2,$3/1024,$4,substr($0,index($0,$5),110)}'
echo "== systemd services by memory"
for u in $(systemctl list-units --type=service --state=running --no-legend | awk '{print $1}'); do
  m=$(systemctl show "$u" -p MemoryCurrent --value 2>/dev/null)
  [[ "$m" =~ ^[0-9]+$ ]] && [ "$m" -gt 52428800 ] && printf "%7.0f MB  %s\n" "$(echo "$m/1048576" | bc)" "$u"
done | sort -rn
echo "== docker containers"
docker stats --no-stream --format '{{.MemUsage}}\t{{.Name}}\t{{.Image}}' 2>/dev/null | sort -h -r
echo "== docker container ports/status"
docker ps --format '{{.Names}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null
echo "== pm2 apps"
pm2 jlist 2>/dev/null | python3 -c 'import sys,json
try:
  for a in json.load(sys.stdin):
    print(f"{a[\"monit\"][\"memory\"]/1048576:7.0f} MB  pm2:{a[\"name\"]}  status={a[\"pm2_env\"][\"status\"]}  restarts={a[\"pm2_env\"][\"restart_time\"]}  cwd={a[\"pm2_env\"].get(\"pm_cwd\")}")
except Exception as e: print("pm2 n/a", e)'
echo "== other users running processes"
ps -eo user,rss --no-headers | awk '{m[$1]+=$2} END{for(u in m) printf "%7.0f MB  %s\n", m[u]/1024, u}' | sort -rn | head
echo "== swap"; swapon --show 2>/dev/null; cat /proc/swaps | tail -n +2 | wc -l
