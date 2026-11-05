# Agent notes

- Python: `.venv` (3.12). Run tools via `.\.venv\Scripts\...` (Windows, PowerShell).
- Tests: `.\.venv\Scripts\python -m pytest` (add `$env:PT_TEST_DB="1"` for live-DB tests).
- Lint: `.\.venv\Scripts\ruff check src tests scripts`.
- Migrations: `alembic revision --autogenerate -m "..."` then `pt db upgrade`. Ask the user before any destructive migration.
- `.env` is gitignored and blocked from agent file tools; modify only via scripts, never print secrets.
- Do NOT deploy to or modify the VPS until the user explicitly approves. Only MySQL access to `paper_trading`.
- Paper trading only: never add order-placement code (tests/test_safety.py enforces this).
- PowerShell quoting breaks inline `python -c` with `@@`/`$`; write a script under `scripts/` instead.
