#!/usr/bin/env bash
# Stop ONLY this app's timers/services and wait for running pt-job@ units to finish before code or schema changes.
# Running jobs are never killed: if one is still active after WAIT_SECONDS, timers are re-enabled and this exits 1.
# Usage (root): WAIT_SECONDS=900 bash quiesce.sh
set -euo pipefail

TIMERS="pt-premarket.timer pt-open.timer pt-intraday.timer pt-postmarket.timer pt-backup.timer pt-health.timer pt-fno-scan.timer"
WAIT_SECONDS=${WAIT_SECONDS:-900}

existing=""
for t in $TIMERS; do
  systemctl cat "$t" &>/dev/null && existing="$existing $t"
done
[ -n "$existing" ] && systemctl stop $existing

running() { systemctl list-units --type=service --state=activating,active,deactivating --no-legend --plain 'pt-job@*' | awk '{print $1}'; }

deadline=$((SECONDS + WAIT_SECONDS))
while [ -n "$(running)" ]; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "still running after ${WAIT_SECONDS}s: $(running | xargs)"
    [ -n "$existing" ] && systemctl start $existing
    echo "deployment aborted; timers restored, jobs left untouched"
    exit 1
  fi
  echo "waiting for: $(running | xargs)"
  sleep 15
done

for s in pt-feed.service pt-fno-feed.service pt-api.service; do
  systemctl cat "$s" &>/dev/null && systemctl stop "$s"
done
echo "quiesced: timers stopped, no pt-job running, feed/api stopped"
