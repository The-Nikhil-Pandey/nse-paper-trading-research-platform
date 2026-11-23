#!/bin/bash
cd /opt/paper-trading/app || exit 1
./.venv/bin/pt model train --promote --reason "universe 15 + vwap/structure/FVG features" > /tmp/retrain2.log 2>&1
echo done >> /tmp/retrain2.log
