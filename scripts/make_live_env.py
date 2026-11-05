"""Write a live .env from the local one: APP_ENV=live, DB_HOST=<server ip>, admin creds removed.
Usage: make_live_env.py OUT_PATH SERVER_IP. Never prints secret values."""
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out, ip = Path(sys.argv[1]), sys.argv[2]
overrides = {"APP_ENV": "live", "DB_HOST": ip, "DB_PORT": "3306", "DB_ADMIN_USER": "", "DB_ADMIN_PASS": "",
             "LIVE_TRADING_ENABLED": "false"}
lines = []
for line in (root / ".env").read_text(encoding="utf-8").splitlines():
    key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
    lines.append(f"{key}={overrides.pop(key)}" if key in overrides else line)
lines += [f"{k}={v}" for k, v in overrides.items()]
out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
print(f"live env written to {out}")
