"""Create .env from .env.example, generating strong random passwords for the app DB user and dashboard.

Values can be pre-seeded through environment variables of the same name (e.g. DB_HOST, DB_ADMIN_PASS).
Refuses to overwrite an existing .env. Never prints secret values.
"""
import os
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
env_path, example = root / ".env", root / ".env.example"
if env_path.exists():
    sys.exit(".env already exists - not overwriting")

generated = {"DB_PASS": secrets.token_urlsafe(24), "DASHBOARD_PASS": secrets.token_urlsafe(16)}
out = []
for line in example.read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        key = line.split("=", 1)[0].strip()
        val = os.environ.get(key) or generated.get(key)
        if val is not None:
            line = f"{key}={val}"
    out.append(line)
env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
print(f"wrote {env_path} (generated: {', '.join(generated)})")
