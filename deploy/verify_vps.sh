#!/usr/bin/env bash
# Post-deploy verification (read-mostly; the dry run writes run_mode=backtest rows and deletes them again).
APP=/opt/paper-trading/app
PT="sudo -u ptapp $APP/.venv/bin/pt"
cd "$APP"
echo "== deployed commit: $(cat $APP/.deploy-commit 2>/dev/null || echo unknown)"
echo "== services"; systemctl is-active pt-api pt-feed; curl -s http://127.0.0.1:8501/api/ping; echo
for s in pt-api pt-feed; do
  systemctl show "$s" -p MemoryCurrent --value | awk -v s="$s" '{printf "%s memory: %.0f MB\n", s, $1/1048576}'
done
echo "== timers / unit results (start-limit-hit must not appear)"
systemctl list-timers 'pt-*' --no-pager
for u in premarket open intraday postmarket backup health; do
  echo "pt-job@$u: $(systemctl show pt-job@$u.service -p Result --value)"
done
systemctl show 'pt-job@intraday.service' -p StartLimitIntervalUSec -p Restart -p TimeoutStartUSec
echo "== promoted model loads (pickle compatibility)"
sudo -u ptapp $APP/.venv/bin/python -c "from pt.model.registry import load_promoted; v,m=load_promoted(); print(v, m.calib_method, len(m.features), 'features')"
echo "== live providers reachable (daily bars, read-only)"
sudo -u ptapp $APP/.venv/bin/python -c "
from datetime import datetime, timedelta
from pt.calendar.trading import IST
from pt.config import get_settings
from pt.data.live import live_providers
now = datetime.now(IST)
for p in live_providers():
    try:
        d = p.get_bars(get_settings().symbol('HDFCBANK'), '1d', now - timedelta(days=7), now)
        print(p.name, 'rows', len(d), 'last', d['ts'].max() if len(d) else None)
    except Exception as exc:
        print(p.name, 'FAILED', type(exc).__name__)"
echo "== live quote snapshot"; sudo -u ptapp cat "$APP/.cache/live_quotes.json" 2>/dev/null | head -c 400; echo
echo "== full open+final dry run for 2026-11-05 (backtest mode, cleaned up)"
sudo -u ptapp $APP/.venv/bin/python scripts/dry_run_open.py 2026-11-05 2>/dev/null | tail -5
echo "== health job"; $PT job health 2>/dev/null | tail -25
echo "== memory"; free -m | head -3
