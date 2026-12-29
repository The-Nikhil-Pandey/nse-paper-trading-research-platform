# Agent notes

## Project (core idea - never lose this)
Automated **paper trading** system for NSE stocks HDFCBANK.NS and INFY.NS (owner: Nikhil).
- Every trading day before open: compute pivot levels (classic; fib/camarilla optional) from previous day,
  build candidate setups (buy near support -> next resistance, sell near resistance, breakouts R1/S1),
  score each with a **calibrated** ML probability (target hit before stop), and freeze suggestions with
  side, entry + trigger rule, target, stop, R:R, qty, gross/cost/net expected profit, probability, reason, validity.
- Abstain by default: only suggest if p >= 0.70 (tunable) AND net expected profit >= Rs 100 after all costs AND R:R >= min.
  2026-11-23 owner relaxed this for the paper-learning phase (more trades = more labels): p >= 0.50, EV >= 0, max 4 open.
- After close: resolve every suggestion (5m -> 60m -> 1d data; same-candle target+stop = loss, marked ambiguous),
  realized net P&L after costs, mistake analysis with context, label ALL candidates (avoid selection bias),
  retrain for next day (no look-ahead: today's data only affects tomorrow), version models, promote only if not worse.
- Walk-forward validation; last 6 months held out once as final test; report CIs, expectancy, PF, drawdown, calibration.
- Costs from config/costs.yaml (Angel One, every value VERIFY); CostCalculator interface (config now, Angel One API later).
- DataProvider interface (yfinance now, Angel One SmartAPI in Phase 6). Nothing else imports yfinance.
- Dashboard (Phase 5): FastAPI + React, overview, suggestions, charts with pivots, trade log CSV, performance,
  calibration, mistakes, model versions, system health, go-live readiness checklist. Basic auth.
- Decisions taken: intraday segment (square-off 15:15), Rs 1,00,000 notional/trade, max 2 open, 3 bps slippage,
  08:45 frozen suggestions + 09:20 cancel-only open gate.
- HARD RULE: LIVE_TRADING_ENABLED=false, no order execution code at all.
- Phase 2 finding (reports/phase2_report.md): model AUC ~0.73 and well calibrated, but no pivot setup is
  profitable after costs; at p>=0.70 & EV>=100 the system abstains almost always. Daily-only labels are
  ~38% ambiguous; Angel One minute history (Phase 6) is the key improvement. Holdout already viewed - forward
  paper trading is the clean test. Promoted model: B_all_open (all labels, rolling 3y, open + context features).
- Phase 3 (reports/phase3_report.md): training universe = symbols + 9 training_symbols; entry-time feature
  (bucketed 60 min) accepted (AUC 0.719->0.754); recency weighting rejected. Suggestions carry a model-derived
  valid window; p shown = min over window. Promoted: v20261105-215747-production. 6-month replay: 7 suggestions,
  1 filled. Late entries (after 11:00) fail strongly. Suggestions immutable via DB trigger.
- Phase 4: `pt job premarket|open|intraday|postmarket|backup|health` (src/pt/jobs/daily.py, maintenance.py),
  daily retrain + gate (src/pt/model/lifecycle.py), Telegram alerts, deploy/ (push.ps1, setup_almalinux.sh,
  systemd). VPS: 2 CPU, ~1.6 GB free RAM -> units capped; peak job memory ~950 MB. Live DB_HOST = VPS public IP
  (pt_app@'%'). Open price = official daily open (pre-open auction), not first 5m bar. NOT deployed yet.
- Phase 5: dashboard = FastAPI (src/pt/api, `pt dashboard`, port 8501) + React/Vite/Tailwind4 in dashboard/
  (dist committed, rebuild with `npm run build`). npm deps pinned to versions >= 7 days old
  (scripts/pick_versions.ps1). Deploy: pt-api.service + nginx deploy/nginx/trade.nikhil-pandey.in.conf + certbot.
  VPS: 2 GB swap added (approved); user chose NOT to stop any other app (master-admin uses ~2 GB in dev mode).
- DEPLOYED to VPS 2026-11-06 (owner approved): /opt/paper-trading/app, user ptapp, 6 pt-*.timer + pt-api.service,
  nginx conf.d/trade.nikhil-pandey.in.conf; pt-https.timer auto-runs certbot once the GoDaddy A record
  `trade -> 72.62.135.252` resolves. Redeploy: `powershell -File deploy\push.ps1 -Server root@<vps>` (commit first).
  Verify: deploy/verify_vps.sh. Local machine must NOT run scheduled jobs (VPS is the live runner).
- Phase 6 (partial, deployed): AngelOneProvider (src/pt/data/angel.py) live on VPS — data.provider=angelone in
  settings.live.yaml only (local dev stays yfinance). TOTP login (SmartConnect 1.5.5, pyotp 2.11.2, logzero,
  websocket_client — also in VPS venv). Angel candles are UNADJUSTED: provider back-adjusts splits/dividends
  via the yfinance actions delegate (verified: 327 daily rows match yfinance exactly across Aug-2025 bonus).
  ANGEL_* in .env; API key is 8 chars (last char lowercase 'l' — devtools, not page, shows it). Static IP
  whitelist = VPS; enforced on ORDERS only — data calls work from anywhere. Bars stored under provider=
  'angelone'; load_bars merges providers preferring the configured one (deep yfinance history kept).
  Indices (is_index) always use yfinance. Angel fetch failure falls back to yfinance per-symbol.
  TODO next: re-resolve ambiguous outcomes w/ Angel 5m (95d), F&O paper support.
- Phases: 1 data (done) -> 2 features/costs/model/report (done) -> 3 suggestions/paper broker/resolution/mistakes (done) ->
  4 daily loop + versioning + deploy files -> 5 dashboard -> 6 Angel One + F&O (paper).

## Incremental repair workflow (owner request, December 2026)
- Complete one repair step, verify it, commit it separately, report the problem/fix/benefit, then wait for "next".
- Do not deploy intermediate steps. Deploy the completed repair set together at the end.
- Scalp regression tests: `pytest tests/test_scalp.py` uses mocked database sessions with the real simulator/cost calculator; it does not validate live DB persistence.
- Scalp entries currently remain limit-touch simulations on the next eligible 5m bar, not immediate market fills. Scalp labels use the suggestion window and timestamps are stored as naive UTC.
- Live broker uses only whole bars starting at/after max(valid_from, frozen_at), ending by square-off. Replay simulation remains unchanged. Historical final trades are not rewritten.
- Dashboard performance/overview, suggestion calibration and readiness use timing-eligible fills; Trade log/CSV retain all records with timing_status and frozen_at. Recorded/excluded P&L is disclosed separately. Timing eligibility is not proof of executable returns. Regression tests: tests/test_timing_reporting.py.

- Training reliability repairs: streamed cost preparation, int8 one-hot features, intermediate dataset/model release, elapsed stage logs. No timeout/resource-limit increase; VPS performance must be measured after final deployment.
- Job runner holds a MySQL advisory lock per job/mode across all slots, handles SIGTERM as a recorded failure, resets retry completion fields, and recovers orphan running rows only after exclusive lock acquisition. SIGKILL cannot be handled in-process; recovery occurs at next invocation. Tests: tests/test_training_reliability.py (mocked DB/lock connection).

- Live-feed repairs (not deployed until final batch): pt-feed.service / `pt job feed` shares Angel NSE LTP quotes with TLS verification, heartbeat, watchdog/reconnect and atomic .cache/live_quotes.json snapshots; only APP_ENV=live may run it. No credentials are written to snapshots. Stream authentication/latency must be checked on VPS at deployment.
- Intraday timer is now once/minute; signals and exits remain completed 5m candle simulations, NOT tick execution. Shared candle cache avoids refetching the same completed bucket. Live providers use one attempt, 10s request timeout and no current-day corporate-action delegate; Angel rate limits trigger a persisted 2-minute cooldown. A shared SQLite cache lock spaces historical requests across provider instances/processes (not only within one process). Other ingestion retry policies remain unchanged.
- Live scalp entries require complete contiguous session candles plus <=15s exchange/receipt-age quotes when paper.require_live_quotes=true (live overlay). Invalid/stale/partial/gap data blocks entries; missing live candles do not expire waiting trades. ATR excludes today's partial daily candle. Feed provenance is saved in scalp candidate features. Tests: tests/test_live_feed.py (synthetic packets/providers, no live auth).

- Execution repair supersedes the earlier touch-only live assumption: strict-bars-v2 live fills require trade-through at limits, no favorable entry/target gap bonus, and contiguous whole bars from the first eligible 5m boundary. Research/replay labels keep legacy simulation defaults. Stop/time slippage remains an assumption, not spread measurement; queues/partial fills are not modeled.
- New closed trades store accounting entry/exit fills and execution/cost-version metadata in cost_breakdown. Historical final rows remain unchanged; API exposes legacy accounting prices from saved cost legs, original stored prices, and reconciliation error. Missing coverage leaves live trades/labels pending rather than inventing square-off/expiry; completed-session unresolved trades appear in health. Rerunning resolution with complete data recovers them; Step 7 extends the pre-existing premarket backlog recovery with bounded rotation, completion counts and postmarket retries.
- Performance separates daily_ml/scalp_heuristic and fill-model/resolution cohorts, distinguishes net-positive from target hits, includes a zero-start drawdown baseline and incremental execution-drag scenarios. Scalp p=0.55 is assumed, excluded from ML calibration/average confidence; scalp creation honors EV>=max(0, configured minimum) and affordable integer quantity. Fee profile 2026-12-19 verifies public NSE equity intraday rates only, not contract notes: exchange 0.0030699% + IPFT 0.0000001%; combined cash fee unchanged. Tests: tests/test_execution_reporting.py, tests/test_scalp.py, tests/test_timing_reporting.py.

- Step 7 research promotion: require fresh latest-session validation, Brier skill, calibration, cost-aware proxy sample/session counts, daily-cluster CI lower bound > 0, positive extra-drag net and drawdown limits. An incumbent is scored on the SAME window only if both its train_to and IST promotion date precede that window. Old recorded validation scores are never references. Insufficient common evidence flags the new refit while existing paper trading continues. The full-data final refit is NOT the validated artifact; metrics explicitly describe recipe validation, not final-refit forward proof. Registry rechecks the incumbent under a row lock before replacing it; nonfinite metrics serialize as null.
- New candidates freeze evaluation.forward.execution_protocol (forward-v2, public strategy/square-off/configured-cost SHA256) in features. Closed trades retain that snapshot and verify it against execution-time config/cost version. Bump PROTOCOL / rule version when signal or execution semantics change; do not silently pool different experiments. Readiness admits only completed prior-day strict 5m reconciled fills, matching creation protocol, valid model training/promotion timestamps, and no unresolved trades/candidates on that date. Statistics are separate per engine/model/cost/policy; only current cohorts affect paper thresholds. Bootstrap resamples whole trading days in small batches, not correlated variants as independent observations. Historical cohorts remain observable; no randomized A/B or executable-profit claim. ready/reliable remain false while spread, queue and partial fills are unvalidated; paper_evidence_sufficient is separate.
- Recovery: premarket and postmarket retry persisted pending symbols/dates (including removed symbols), at most paper.pending_recovery_days_per_run (20) per call, rotating via .cache/live_recovery.json under a shared recovery advisory lock. Per-day resolve locks serialize finalization across job types. Missing daily data does not block other symbols or available 5m resolution. New live labels require a complete valid contiguous 5m session through square-off, preventing wins-only partial labels; historical final rows are not rewritten. Partial completion remains pending and health includes candidate backlog. Awaiting-input postmarket runs return a recorded failed status with details/warning, without raising an input-only error into an endless systemd restart loop; later scheduled recovery retries. Runtime errors still follow normal failure handling. Tests: tests/test_promotion_evidence.py (mocked DB/models/locks; no live training validation).

- Opening-input repair: daily ML accepts only one finite positive current-session daily-open field with an aware timestamp at session open, after the session starts. No 09:15/09:20 intraday proxy, prior-day value, duplicate or nonfinite open. Other same-day OHLCV fields are not features. One 15-minute batch deadline covers all symbols, using single-attempt live providers with daily-field fallback and round-robin retries. A read-only daemon worker keeps a hung SDK from blocking the CLI deadline; late results cannot mutate returned inputs, and stop requests prevent subsequent probes. In-flight SDK reads cannot be forcibly cancelled in-process; the daemon ends on CLI exit. Missing stocks are excluded from planning, history is loaded only for usable stocks, and any missing inputs produce failed job status/diagnostics without an input-only exception/restart storm. All-missing data does not freeze a misleading no-trade decision. Protocol bumped to forward-v2 for this input-policy change. Tests: tests/test_opening_data.py (synthetic providers, fake-clock outage, blocked SDK, no live DB).
- Deployment hardening (done locally, not yet deployed): push.ps1 checks every native git/python/scp/ssh exit code, refuses a dirty/untracked tree, always deletes local temp env/tar, runs deploy/quiesce.sh (stops only pt-* timers, waits up to -WaitSeconds for running pt-job@ units without killing them - on timeout it restores timers and aborts - then stops feed/api), backs up previous code to /var/backups/paper-trading/code_*.tar.gz (no .env/.venv/.cache), prunes files deleted from the repo via .deploy-manifest (first deploy: only src/pt/*.py and dashboard/dist), writes .deploy-commit. setup_almalinux.sh also quiesces, takes `pt job backup --force` before migrations, installs drop-ins and reset-failed. Failure after quiesce leaves timers stopped (fail closed). This batch has NO schema migration (db/models.py unchanged since the last deploy).
- VPS finding 2026-12-19: pt-job@intraday hit systemd start-limit (template 4 starts/2h) - on 2026-12-18 only 11 scans ran, 69 were blocked. Fix: drop-ins pt-job@intraday/health.service.d/override.conf (StartLimitIntervalSec=0, Restart=no, TimeoutStartSec=300); pt-feed uses Restart=always without start limit. verify_vps.sh checks unit Results, deployed commit, providers, quote snapshot. scripts/smoke_api_readonly.py runs every dashboard query read-only (calibration ~35s over WAN; measure on VPS).
- DEPLOYED 2026-12-19 (Sat, owner approved) all repair commits via push.ps1; verify_vps.sh clean: api+feed active, unit Results success, intraday StartLimitIntervalUSec=0, model v20261216-101146-daily loads, Angel+yfinance reachable, dry run OK, health ok, VPS dashboard queries <=1s, HTTPS 200. Pre-deploy baseline (timing-eligible live): 11 trades/7 days, net Rs 1,728.72, PF 1.76, max DD -2,268; recorded 35 trades net Rs 715.56; scalp 0 trades; forward-v2 cohort 0 trades. Still unverified until Monday's session: Angel websocket ticks, scan cadence, training runtime/memory (VPS swap was ~full at deploy). Windows PowerShell -File returns exit 1 when outer stderr is redirected even on success - read the "deployed commit" line. dry_run_open.py leaves run_mode=backtest suggestions/paper_trades (immutable), not live.
- Non-live open_job (scripts/dry_run_open.py) uses the stored official daily open; live opening fetch returns immediately for a non-current day instead of waiting the 15-minute budget.

## Environment
- Python: `.venv` (3.12). Run tools via `.\.venv\Scripts\...` (Windows, PowerShell).
- Tests: `.\.venv\Scripts\python -m pytest` (add `$env:PT_TEST_DB="1"` for live-DB tests).
- Lint: `.\.venv\Scripts\ruff check src tests scripts`.
- Migrations: `alembic revision --autogenerate -m "..."` then `pt db upgrade`. Ask the user before any destructive migration.
- `.env` is gitignored and blocked from agent file tools; modify only via scripts, never print secrets.
- DB: remote MariaDB 10.11 on the VPS, database `paper_trading`, app user `pt_app` (limited to that DB).
- Do NOT deploy the app to the VPS until the user explicitly approves. Never touch other databases/apps on it.
- VPS security (done with owner approval): SSH keys only, fail2ban (sshd, mysqld-auth, recidive). Scripts in deploy/security.
  Run remote scripts with: `(Get-Content x.sh -Raw) -replace "`r","" | ssh -o BatchMode=yes root@<vps> "bash -s"`.
- PowerShell quoting breaks inline `python -c` with `@@`/`$`; write a script under `scripts/` instead.

## F&O probability learning (local repair batch; not deployed)
- `src/pt/fno/ml.py` uses decision-time `features.learning` snapshots only; legacy rows without matching schema/settings remain excluded from ML, but eligible rows still feed the descriptive stats.
- Chronological split: at least 35 observed sessions, last 10 held out, preceding 5 for calibration, earlier sessions for fitting. Minimum samples/classes, Brier versus training prior, calibration error, selected net after configured costs and whole-day bootstrap gates apply. No final refit; incumbent comparisons require a common unseen window. This is selected executed-paper evidence, not all candidates or executable-profit proof.
- Promoted JSON artifacts activate only on a later IST date, expire after 7 calendar days for inference, and require exact settings/schema match. Stale incumbents remain comparison references for retraining. Training dependencies load only in the nightly fitting path.
- New additive table `fno_models`: at final approved deployment run `pt db fno-upgrade` as ptapp before restarting API/scans, then run `pt job fno-learn` after session close. This command creates missing F&O tables only; it does not create/grant databases or alter existing tables.
- Verification: `.venv/Scripts/python -m pytest tests/test_fno_ml.py tests/test_fno.py`; full suite `.venv/Scripts/python -m pytest tests`; `ruff check src tests scripts`; frontend `npm run build` in dashboard/. Keep built assets committed.
- Shadow repair adds `fno_shadow` and `fno_recovery` via the same additive `pt db fno-upgrade`. Scans sample strategy-qualified opportunities from fresh completed 5m source bars even when admission capacity/learning gates block them; one active shadow per underlying plus the configured cooldown prevents overlapping duplicates. Feed-driven shadow state uses an independent worker, is persisted in its own tables and is separate from FnoTrade/FnoOutcome, totals, ML fitting and position limits. Stale/missing coverage becomes incomplete, never an invented exit.
- Postmarket recovery uses at least 20 closed shadows across 5 sessions, most recent 30 closes within 30 calendar days, no incomplete/pending captures in that evidence window, matching settings/policy, a current-session closed outcome and positive whole-day-bootstrap net after an extra 1 bp per leg. Only samples created after the latest eligible nonpositive paper outcome qualify. Prior-day approvals expire after 7 calendar days; a new eligible nonpositive paper outcome immediately revokes them. Recovery bypasses only stats/throttle gates, at most one paper attempt per underlying/setup/day (claimed under a recovery-row lock in the same transaction as the paper trade), never operational risk limits or the promoted ML gate. Shadow model evidence is not mixed into executed-paper ML training. Schema bumped to `fno-net-positive-v2-shadow-probation` for this admission-policy change.
- Shadow regression tests: `.venv/Scripts/python -m pytest tests/test_fno_shadow.py` (isolated SQLite, synthetic quotes; no live execution or profitability validation).
