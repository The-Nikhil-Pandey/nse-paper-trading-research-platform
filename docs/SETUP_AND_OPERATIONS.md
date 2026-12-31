# NSE Paper Trading System (HDFCBANK, INFY)

Pivot-level trade setups + calibrated ML probability, with a daily learn-from-outcomes loop.
**PAPER TRADING ONLY.** `LIVE_TRADING_ENABLED` must be `false`; the app refuses to start otherwise and
no order-execution code exists in this codebase (a unit test enforces this).

Status: **Phase 5 complete** (dashboard). **Phase 4 complete** (daily automation, retraining gate, alerts, backups, deploy files ready - not yet
deployed). Phase 3 complete (suggestions, paper broker, outcome resolution, mistake analysis, replay mode).
Honest results: `reports/phase2_report.md`, `reports/phase3_report.md`.

Replay commands: `pt replay run START END`, `pt replay report`, `pt replay patterns`, `pt replay reset --yes`.

Model commands: `pt model experiment [--holdout]` (walk-forward selection; the holdout flag is meant to be used
once), `pt model train [--promote]` (train on all data and store a new version in `model_versions`).

---

## 1. Setup (local, Windows)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"      # or: pip install -r requirements.lock && pip install -e . --no-deps
python scripts\init_env.py                     # creates .env from .env.example with generated passwords
# edit .env: DB_HOST, and DB_ADMIN_USER / DB_ADMIN_PASS temporarily
.\.venv\Scripts\pt db bootstrap                # creates database `paper_trading` + limited user `pt_app`
# now remove DB_ADMIN_* values from .env
.\.venv\Scripts\pt db upgrade                  # Alembic migrations
.\.venv\Scripts\pt data calendar               # NSE trading calendar table
.\.venv\Scripts\pt data download               # 1d (6y), 60m (~730d), 5m (~60d) for all symbols
.\.venv\Scripts\pt data validate               # re-validate what is stored
.\.venv\Scripts\python -m pytest               # unit tests; PT_TEST_DB=1 also runs live-DB tests
```

## 2. Configuration

| File | Purpose |
|---|---|
| `.env` (gitignored) | `APP_ENV` (local/live), `LIVE_TRADING_ENABLED=false`, DB credentials, future API secrets |
| `config/settings.yaml` | symbols, intervals, look-backs, validation thresholds, strategy thresholds, model params |
| `config/settings.<env>.yaml` | overrides deep-merged for `APP_ENV=local` or `live` |
| `config/costs.yaml` | brokerage / STT / exchange / SEBI / stamp / GST per segment, every value marked **VERIFY** |
| `config/holidays.yaml` | manual NSE holiday / special-session overrides |

Switching data provider = `data.provider` in settings. Switching cost calculator = `costs.calculator`.

## 3. Data design

### Prices and corporate actions (important)
yfinance does not provide truly unadjusted history. We store, per bar:
- `open/high/low/close`: **split/bonus-adjusted, not dividend-adjusted** -> used for pivots and trade simulation.
  Within one day all levels are consistent, which is all pivots need. Side effect: rupee costs for
  pre-split days are computed on scaled prices (small, documented error; Angel One data can fix later).
- `adj_close`: split **and** dividend adjusted -> used only for return/momentum features.
- `corporate_actions` table: splits/bonuses and dividends (e.g. HDFCBANK 1:1 bonus, ex 2025-08-26).

### Immutability and versioning
`price_bars_raw` is **append-only** (DB triggers reject UPDATE/DELETE). If the provider changes a bar
(re-adjustment, late volume correction) a new `version` row is inserted; the `price_bars` view exposes the
latest version. Re-running a download with unchanged data inserts nothing (idempotent).
Bars still forming at download time are never stored (daily bar only after 16:00 IST).

### Validation (nothing silently ignored)
Every run writes issues to `data_quality_issues`, linked to its `ingestion_runs` row:
- **error** (row rejected): NaN prices, non-positive prices, OHLC inconsistency > 0.5%
- **warning** (row kept, flagged): duplicates, missing sessions, bars on non-trading days, zero volume,
  return outliers (> 6 rolling sigma), intraday gaps, incomplete sessions (< 95% of bars)
- **info**: outliers explained by a split, known yfinance quirks (09:15 bar reports volume 0)

### Timestamps
All DB datetimes are UTC; `trade_date` is the IST session date. Daily bars are stamped at 09:15 IST.

## 4. Commands

| Command | What it does |
|---|---|
| `pt db bootstrap` | one-time: create DB + `pt_app` user (needs DB_ADMIN_* temporarily) |
| `pt db upgrade` | apply migrations |
| `pt db check` | connectivity + table list |
| `pt data calendar` | upsert trading calendar |
| `pt data download [--symbol X] [--interval 5m]` | download, validate, append |
| `pt data validate` | re-validate stored bars |

## 5. Security notes
- The app connects as `pt_app`, which only has privileges on `paper_trading.*`.
- The MySQL server (MariaDB 10.11) currently has **SSL disabled** and listens on `0.0.0.0:3306`: traffic,
  including the password, crosses the internet in clear text. Recommended: SSH tunnel
  (`ssh -L 3307:127.0.0.1:3306 root@<vps>` and `DB_HOST=127.0.0.1`, `DB_PORT=3307`), then firewall 3306.
- On the VPS (`APP_ENV=live`) set `DB_HOST=127.0.0.1`.

## 6. VPS access hardening (applied 2026-11-05, scripts in `deploy/security/`)

- SSH: **keys only** (`PasswordAuthentication no`, `PermitRootLogin prohibit-password`, `MaxAuthTries 3`),
  config in `/etc/ssh/sshd_config.d/01-hardening.conf`. Allowed keys in `/root/.ssh/authorized_keys`:
  `careerofnikhil@gmail.com (RSA) SHA256:Cn6TWI6/...` (main laptop) and `astrapeak@Nikhil (ED25519)`.
  Backup of the previous state: `/root/security-backup-<timestamp>/` (contains `rollback.sh`).
- fail2ban (firewalld rich rules): `sshd` and `mysqld-auth` jails ban an IP for 1h after 5 failures in 10 min,
  doubling on each repeat (max 1 week). `recidive`: 3 bans in a day -> all ports blocked for 1 week.
  The server's own IP, localhost and docker networks are never banned.

### How to unblock (run on the VPS)
```bash
fail2ban-client status                       # list jails
fail2ban-client status sshd                  # banned IPs for SSH (also: mysqld-auth, recidive)
fail2ban-client set sshd unbanip 1.2.3.4     # unban one IP from one jail
fail2ban-client unban 1.2.3.4                # unban an IP from every jail
fail2ban-client unban --all                  # clear all bans
```
### If you are locked out of SSH yourself
1. Your key never fails, so a ban is unlikely. If it happens: reconnect your mobile data / restart the router
   (Jio gives a new IP, bans are per IP) or wait 1 hour.
2. Hostinger hPanel -> VPS -> Manage -> **Web Console**. It is a serial console, not SSH, so it works even with
   password SSH disabled and while banned. Log in with the Linux root password (reset it in hPanel if needed),
   then run the unban commands above.
3. Last resort, hPanel -> Settings: "Reset SSH configuration" / "Reset firewall", or Emergency mode.
### Add a new device's key later
On the VPS: `echo "<public key line>" >> /root/.ssh/authorized_keys` (only from an already-trusted session).

## 7. Daily automation (Phase 4)

| Time (IST, Mon-Fri) | Job | What it does |
|---|---|---|
| 08:30 | `pt job premarket` | download data (14 symbols), finish any unresolved past day, retrain, promotion gate |
| 09:22 | `pt job open` | official open price, score candidates, FREEZE suggestions (or "no trade" + reason), Telegram |
| every 5 min 09:00-15:55 | `pt job intraday` | advance live paper trades with completed 5m bars, alert on entry/exit |
| 16:05 | `pt job postmarket` | download full day, final resolution with costs, label all candidates, mistakes, day summary |
| 23:00 daily | `pt job backup` | gzipped mysqldump of `paper_trading` only, keeps 14 days |
| every 30 min 07:00-23:30 | `pt job health` | data freshness + job status; alerts only when problems change |

NSE holidays are skipped inside each job. Re-running a job never duplicates work (`job_runs` idempotency key).
A failure alerts on Telegram, and systemd retries (every 3 min, up to 4 times).

**Daily retraining + gate:** the challenger is trained on data before the last 40 trading days and scored on them.
It is promoted only if it beats the base-rate Brier, is not worse than the promoted model's validation Brier
by more than 0.01, uses >= 100 validation trades, and its training set did not shrink by more than 10%. Otherwise
it is stored as `flagged` and you get an alert. Old non-promoted model binaries are pruned after 30 versions
(metadata is kept forever).

**Telegram alerts (free):** create a bot with @BotFather, send it any message, get your chat id from
`https://api.telegram.org/bot<TOKEN>/getUpdates`, put `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`,
then run `pt job alert-test`.

## 8. Dashboard (Phase 5)

FastAPI backend (`src/pt/api/`) + React 19 / Vite / Tailwind 4 / Lightweight Charts / Recharts (`dashboard/`).
Pages: Overview, Today's suggestions, Charts (pivots + entry/target/stop), Trade log (filters + CSV), Performance,
Accuracy & calibration, Mistake analysis, Learning history, System health, Go-live readiness. Dark/light theme,
responsive, tooltips on every metric, Live/Replay switch.

```powershell
.\.venv\Scripts\pt dashboard                  # http://127.0.0.1:8501 (serves dashboard/dist)
cd dashboard; npm install; npm run dev        # frontend dev server on :5173 (proxies /api)
npm run build                                 # rebuild dist (committed; the VPS serves it, no Node needed)
```
Login: `DASHBOARD_USER` / `DASHBOARD_PASS` from `.env`. Signed httpOnly session cookie, 5 failed logins ->
15 min lockout, nginx rate limit on login, read-only API (the only POST routes are login/logout).
On the VPS: `pt-api.service` (127.0.0.1:8501, max 500 MB) behind nginx at `https://trade.nikhil-pandey.in`
(free Let's Encrypt). Needs a DNS **A record**: `trade` -> VPS IP.

## 9. Deployment (AlmaLinux) - run ONLY when approved

VPS resources (checked 2026-11-06): 2 CPUs, ~1.6 GB free RAM (other apps use 6 GB), Python 3.12, systemd 257.
Measured peak memory of the heaviest step (dataset + 2 trainings) is ~950 MB; units are capped at
MemoryHigh=1200M / MemoryMax=1800M / CPUQuota=150% so other apps are never starved.

From the laptop (code must be committed):
```powershell
powershell -File deploy\push.ps1 -Server root@<vps-ip>
```
It ships `git archive HEAD`, writes a live `.env` (APP_ENV=live, DB_HOST=<vps ip>, admin creds removed, 0600),
and runs `deploy/setup_almalinux.sh`: system user `ptapp`, venv in `/opt/paper-trading/app/.venv`,
`pt db upgrade`, systemd `pt-job@.service` + 6 timers, logs in `/var/log/paper-trading`, backups in
`/var/backups/paper-trading`.

Useful on the VPS:
```bash
systemctl list-timers 'pt-*'                     # schedule
journalctl -u pt-job@open -n 100                 # logs of one job
sudo -u ptapp /opt/paper-trading/app/.venv/bin/pt job health
systemctl disable --now pt-intraday.timer        # pause one job
```
Off-site backup copy (from the laptop): `scp root@<vps-ip>:/var/backups/paper-trading/*.sql.gz .\backups\`
