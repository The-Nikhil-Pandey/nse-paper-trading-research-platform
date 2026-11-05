#!/usr/bin/env bash
# Add a 2 GB swap file (idempotent). Low swappiness: swap is used only under memory pressure.
set -euo pipefail
if swapon --show=NAME --noheadings | grep -q '^/swapfile$'; then
  echo "swap already active"; swapon --show; exit 0
fi
[ -f /swapfile ] || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
chmod 600 /swapfile
mkswap /swapfile >/dev/null
swapon /swapfile
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap defaults 0 0' >> /etc/fstab
echo 'vm.swappiness=10' > /etc/sysctl.d/99-paper-trading-swap.conf
sysctl -q -p /etc/sysctl.d/99-paper-trading-swap.conf
swapon --show; free -m | head -3
