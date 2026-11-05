#!/usr/bin/env bash
# Post-deploy verification (read-mostly; the dry run writes run_mode=backtest rows and deletes them again).
APP=/opt/paper-trading/app
PT="sudo -u ptapp $APP/.venv/bin/pt"
cd "$APP"
echo "== api service"; systemctl is-active pt-api; curl -s http://127.0.0.1:8501/api/ping; echo
systemctl show pt-api -p MemoryCurrent --value | awk '{printf "api memory: %.0f MB\n", $1/1048576}'
echo "== promoted model loads (pickle compatibility)"
sudo -u ptapp $APP/.venv/bin/python -c "from pt.model.registry import load_promoted; v,m=load_promoted(); print(v, m.calib_method, len(m.features), 'features')"
echo "== yfinance reachable from this server"
sudo -u ptapp $APP/.venv/bin/python -c "
from datetime import date; from pt.jobs.daily import _today_open
print('HDFCBANK open 2026-11-05 =', _today_open('HDFCBANK', date(2026,11,5), 0))"
echo "== full open+final dry run for 2026-11-05 (backtest mode, cleaned up)"
sudo -u ptapp $APP/.venv/bin/python scripts/dry_run_open.py 2026-11-05 2>/dev/null | tail -5
echo "== health job"; $PT job health 2>/dev/null | tail -25
echo "== DNS for trade.nikhil-pandey.in"
getent ahostsv4 trade.nikhil-pandey.in | head -1; grep -n "nikhil-pandey" /etc/hosts
dig +short trade.nikhil-pandey.in @1.1.1.1 2>/dev/null || nslookup trade.nikhil-pandey.in 1.1.1.1 2>/dev/null | tail -2
echo "== memory"; free -m | head -3
