# NSE Paper Trading Research Platform
## Comprehensive Research, Architecture, Operations, Security, Evidence, and Roadmap

**Document date:** 31 December 2026  
**Implementation baseline:** Git commit `a436e20ced3c65525ba872a437e853ffbc2a8de9`  
**Project owner:** Nikhil  
**Scope:** NSE equity intraday and NFO futures research, strictly through simulated paper execution  
**Audience:** Project owner, engineers, quantitative researchers, reviewers, and prospective collaborators

> **Read this first:** This is a working paper-trading research and monitoring platform, not a proven money-making product, investment service, or real-order execution platform. It contains no real-order execution implementation. Software correctness, predictive skill, profitable paper results, and executable real-money profitability are four different claims. None should be substituted for another.

> **Documentation boundary:** This document explains the reviewed implementation, its research history, the last recorded deployment evidence, known limitations, and proposed next steps. It does not reproduce secrets, private keys, passwords, broker tokens, or customer/account identifiers. It is not a new live-server audit. Source paths below are relative to the repository root. Runtime configuration and evidence must be rechecked before operational decisions.

---

## Contents

1. [Executive summary](#1-executive-summary)
2. [Objectives, boundaries, and terminology](#2-objectives-boundaries-and-terminology)
3. [Architecture and technology](#3-architecture-and-technology)
4. [Instrument universes and contract selection](#4-instrument-universes-and-contract-selection)
5. [Data engineering and time semantics](#5-data-engineering-and-time-semantics)
6. [Equity research and strategy engines](#6-equity-research-and-strategy-engines)
7. [Paper execution and accounting](#7-paper-execution-and-accounting)
8. [Futures signal and admission pipeline](#8-futures-signal-and-admission-pipeline)
9. [Futures candle persistence and continuity](#9-futures-candle-persistence-and-continuity)
10. [Learning, models, and promotion](#10-learning-models-and-promotion)
11. [Shadow research and bounded recovery](#11-shadow-research-and-bounded-recovery)
12. [Database and audit design](#12-database-and-audit-design)
13. [Dashboard and API](#13-dashboard-and-api)
14. [Daily automation and reliability](#14-daily-automation-and-reliability)
15. [Security design and limitations](#15-security-design-and-limitations)
16. [Deployment, backup, and recovery](#16-deployment-backup-and-recovery)
17. [Verification and testing](#17-verification-and-testing)
18. [Research findings and implementation history](#18-research-findings-and-implementation-history)
19. [Known limitations and priority audit register](#19-known-limitations-and-priority-audit-register)
20. [Forward research and development roadmap](#20-forward-research-and-development-roadmap)
21. [Capital, returns, and real-money readiness](#21-capital-returns-and-real-money-readiness)
22. [Reproducibility and operator guide](#22-reproducibility-and-operator-guide)
23. [Source map and handover checklist](#23-source-map-and-handover-checklist)
24. [Glossary and final assessment](#24-glossary-and-final-assessment)

---

## 1. Executive summary

### 1.1 What has been built

The project is an automated research environment for observing Indian markets, generating rule-based and model-scored trade ideas, simulating their execution, calculating transaction-cost-adjusted outcomes, evaluating mistakes, and using eligible outcomes to inform later decisions.

It contains two related but deliberately separated trading research systems:

| System | Instruments | Decision mechanisms | Storage |
|---|---|---|---|
| Equity engine | A configured universe of 15 NSE stocks | Daily pivot/VWAP-level candidates, calibrated probability models, and intraday heuristic scalp setups | Main `paper_trading` database |
| F&O engine | Configured index and stock futures, resolved from the broker instrument master | Opening-range and VWAP-proxy signals, breadth regime, cost checks, learned gates, optional validated probability model | Separate `paper_trading_fo` database |

Supporting capabilities include:

- Historical daily and intraday data acquisition.
- Corporate-action-aware price handling.
- Live Angel One data feeds and shared quote snapshots.
- Tick-built charts and multiple display timeframes.
- Paper entry/exit watchers and bar-based resolution paths.
- Detailed gross, cost, and net accounting.
- Immutable equity suggestions and versioned raw-price history.
- Chronological model development and promotion safeguards.
- F&O shadow scenarios for observing opportunities that paper admission may block.
- A browser dashboard with authentication, trade logs, learning status, and system health.
- VPS services, timers, deployment scripts, backup tooling, and verification commands.

### 1.2 What the platform does not establish

The implementation does not establish that any strategy will earn a particular daily or monthly amount. It does not show that a month of learning automatically produces a profitable model. It does not contain options strategies merely because the subsystem is called F&O. It does not provide a separate intelligent agent per stock, an autonomous general-purpose market analyst, or a system that invents and validates arbitrary strategies without human research governance.

The platform's immediate value is **measurement, reproducibility, controlled experimentation, and honest rejection of unsupported ideas**. Its eventual economic value depends on finding an edge that survives unseen data, realistic costs, operational interruptions, and execution validation.

### 1.3 Status vocabulary

- **Implemented:** A code path exists in the reviewed baseline.
- **Configured:** A setting is present; this does not prove the market currently provides the instrument or that a signal will qualify.
- **Tested:** Covered by the described tests, often using synthetic data or isolated databases.
- **Previously observed on VPS:** Recorded deployment or runtime evidence from the prior session, not a fresh guarantee.
- **Proposed:** A future task, not a shipped feature.
- **Unproven:** No adequate evidence currently supports the claim.

---

## 2. Objectives, boundaries, and terminology

### 2.1 Research questions

The platform is intended to answer:

1. Can a defined setup predict a useful intraday move better than an appropriate baseline?
2. Does that predictive information survive brokerage, taxes, slippage, and abstention rules?
3. Does the effect persist across sessions rather than relying on one exceptional day?
4. Are results stable across stocks, regimes, execution policies, and model versions?
5. Can the system identify when the evidence is insufficient and stop admitting a setup?
6. Can a blocked setup recover through fresh independent observation rather than permanent blindness?
7. Can the same decision be reconstructed from its frozen inputs and version metadata?

### 2.2 Non-negotiable boundaries

- `LIVE_TRADING_ENABLED=false` is mandatory.
- Enabling that flag does not enable trading; configuration/safety guards reject the mode.
- Broker integration is for market data, not order submission.
- No future outcome may be supplied to an earlier decision.
- Missing observations must not be converted into invented profitable fills.
- Historical faulty records remain visible; evidence eligibility is filtered rather than history silently rewritten.
- Shadow results, replay results, and executed paper results must remain distinguishable.
- F&O trades and accounting remain separate from equity trades and accounting.
- Deployment requires explicit owner approval.

### 2.3 Important distinctions

**Live data versus live trading:** `APP_ENV=live` means the VPS runner processes current market data. It does not mean real money is traded.

**Candidate versus suggestion versus trade:** A candidate is a possible setup. A suggestion is a selected, frozen decision. A paper trade records the simulated lifecycle of that decision.

**Target hit versus profitable trade:** Target hit describes an exit trigger. A win for net-profit analysis requires positive net P&L after costs.

**Confidence versus certainty:** A calibrated probability is a population estimate under a model and dataset, not a promise about an individual trade. A heuristic probability is an assumption, not calibration.

**More observations versus more independent evidence:** Many trades during one trend day are correlated. Learning quality depends on independent sessions, regimes, data quality, and experimental control, not just raw trade count.

---

## 3. Architecture and technology

### 3.1 Logical architecture

```text
                           Historical providers
                     Angel One / yfinance fallback
                                  |
                   Validation, calendars, normalization
                                  |
                     Versioned equity price storage
                                  |
                 Features -> candidates -> calibrated model
                                  |
                       Frozen equity suggestions
                                  |
Angel NSE live feed -> quote book -> equity tick watcher / bar broker
       |                          |                     |
       +-> snapshots/charts       +---------------------+
                                                        |
                                                Trades and outcomes
                                                        |
                                     Mistakes / reporting / retraining

Angel NFO live feed -> validated F&O quote/candle book
                                  |
                         Complete observed 5m bars
                                  |
                    Regime -> strategy -> admission gates
                         |                        |
                  Separate shadow capture     F&O paper trades
                         |                        |
                  Shadow worker             F&O tick watcher
                         |                        |
                  Recovery assessment       Eligible outcomes
                         +-----------+------------+
                                     |
                         Nightly stats / model training
                                     |
                         Later-day decisions only

Both subsystems -> authenticated FastAPI -> React dashboard
systemd -> scheduling, service isolation, failure handling
```

### 3.2 Technology stack

| Layer | Technology and role |
|---|---|
| Backend/runtime | Python; project environment uses Python 3.12, package minimum is Python 3.11 |
| CLI | Typer, exposed as `pt` |
| Data | pandas, NumPy, provider abstractions, Angel SmartAPI, yfinance |
| Database | MariaDB/MySQL, SQLAlchemy ORM, PyMySQL |
| Main schema migration | Alembic |
| Statistical/model stack | scikit-learn, LightGBM, SciPy |
| Configuration | Pydantic settings and YAML |
| Scheduling/calendar | systemd timers and `exchange_calendars` with overrides |
| HTTP/WebSocket API | FastAPI and Uvicorn |
| Frontend | React, TypeScript, Vite, Tailwind, TanStack Query |
| Visualization | Lightweight Charts and Recharts |
| Reverse proxy | Nginx with HTTPS through Certbot/Let's Encrypt |
| Verification | pytest, Ruff, TypeScript/Vite build, VPS verification tools |

Dependency declarations are in `pyproject.toml` and `dashboard/package.json`; lockfiles and installation scripts are part of reproducibility. The Angel SDK/feed dependency environment should be checked separately because not every operational integration is represented by the short architectural dependency list.

### 3.3 Process separation

- `pt-api.service`: dashboard/API process.
- `pt-feed.service`: equity data feed with tick-level paper observation.
- `pt-fno-feed.service`: separate futures feed, paper watcher, and independent shadow worker.
- `pt-job@<job>.service`: scheduled one-shot jobs.
- MariaDB: persistence, separate databases but shared server infrastructure.
- Nginx: external HTTPS entry point and WebSocket proxy.

Database separation is logical, not a complete security boundary: the systems share infrastructure and connection credentials. A VPS outage can affect both.

---

## 4. Instrument universes and contract selection

### 4.1 Equity universe

The current `config/settings.yaml` lists:

HDFCBANK, INFY, ICICIBANK, KOTAKBANK, AXISBANK, SBIN, INDUSINDBK, TCS, WIPRO, HCLTECH, TECHM, RELIANCE, TATASTEEL, LT, and MARUTI.

Context series are NIFTY, BANKNIFTY, and India VIX. The current extra `training_symbols` list is empty; earlier research used a smaller traded universe and additional training-only stocks. Historical report universes must not be mistaken for the current configuration.

### 4.2 Futures universe

`config/fno.yaml` contains **23 configured underlyings**:

- Indices: NIFTY, BANKNIFTY, FINNIFTY.
- Stocks: RELIANCE, HDFCBANK, ICICIBANK, SBIN, AXISBANK, KOTAKBANK, BAJFINANCE, INFY, TCS, HCLTECH, LT, TATAMOTORS, TATASTEEL, HINDALCO, JSWSTEEL, MARUTI, M&M, SBILIFE, TITAN, ADANIENT.

Earlier runtime checks observed **22 resolved contracts**. The distinction matters: configured universe size is not the same as resolved, subscribed, fresh, or strategy-ready size. Missing instrument-master matches or stale/insufficient data must be investigated rather than hidden.

The universe is manually curated. It is not automatically ranked by measured turnover, spread, or open interest. Descriptions such as “liquid stocks” express the selection intention, not a continuously verified top-liquidity ranking.

### 4.3 Contract resolution

`src/pt/fno/instruments.py`:

1. Loads the broker instrument master.
2. Filters NFO records to `FUTSTK` and `FUTIDX`.
3. Matches configured underlying names.
4. Parses expiry and lot size.
5. Sorts available futures by expiry.
6. Selects the nearest contract satisfying the configured two-calendar-day buffer where possible.
7. Caches resolved contracts for up to 20 hours.

If no contract satisfies the buffer, the implementation falls back to the earliest available non-past candidate. Therefore the buffer is a preference with fallback, not an absolute ban.

Contract rollover and lot-size lookup are automated, but underlying selection is not. Cached instrument validity requires an additional audit: the current cache predicate contains an unconditional `or True`, so expiry validity does not actually invalidate an otherwise age-valid cache. This is documented as an implementation issue, not claimed as repaired here.

### 4.4 Futures, not options

The implemented F&O strategy engine trades simulated futures. Options-related entries in the general cost configuration do not constitute an options engine. There is no implemented options-chain selection, strike/expiry optimization, Greeks management, volatility-surface model, or multi-leg options execution framework.

---

## 5. Data engineering and time semantics

### 5.1 Provider abstraction

`src/pt/data/base.py` and the provider factory isolate provider behavior from strategy code. Local/default configuration uses yfinance. The live overlay uses Angel One, with yfinance fallback behavior and index-series handling.

Configured history includes approximately six years of daily data, 729 days of hourly lookback, and 59 days of five-minute data in the base configuration. The Angel live overlay extends the requested five-minute lookback to 95 days. These are requested windows, not a guarantee that every instrument/provider returns complete history.

### 5.2 Corporate actions

The equity data design distinguishes:

- Split/bonus-adjusted OHLC used for internally consistent price levels and simulation.
- Dividend-adjusted close used for return/momentum features.
- Explicit corporate-action records.

Angel historical prices and yfinance adjustment behavior differ. The Angel provider includes corporate-action adjustment/delegation logic to avoid mixing incompatible price scales. Historical rupee costs on adjusted pre-split prices remain a research caveat.

### 5.3 Raw data versioning

The main database stores raw-price versions rather than overwriting a previously observed price record. Database triggers protect append-only raw bars; a latest-version view exposes the current version. Repeated ingestion of unchanged observations is intended to be idempotent.

Data-quality findings are attached to ingestion runs, allowing a reviewer to distinguish a clean dataset from one accepted with warnings.

### 5.4 Validation

Checks include nonfinite/nonpositive prices, OHLC geometry, duplicate observations, trading-day alignment, missing sessions, intraday gaps, incomplete sessions, zero volume, and unusual returns. Errors can reject rows; warnings preserve observability without silently treating data as clean.

A gap warning in a historical dataset is different from permission to execute on missing live coverage. Execution paths can impose stricter continuity rules than general ingestion.

### 5.5 Time and official opening input

Market scheduling uses `Asia/Kolkata`. Regular configured hours are 09:15–15:30 IST, with simulated intraday square-off at 15:15.

The equity database convention is UTC timestamps and IST `trade_date`. F&O paths currently write several naive timestamps derived from IST wall-clock time. These conventions are not interchangeable; cross-subsystem queries and future migrations must preserve the distinction. A unified explicit timestamp contract is a roadmap item.

For the daily equity model, the current session's official daily-open field is allowed only after the session opens. A first five-minute candle or arbitrary intraday tick is not accepted as a substitute. Inputs must be finite, positive, unambiguous, correctly session-stamped, and current.

The opening-input job has a shared 15-minute batch deadline, bounded provider attempts, and retry coordination. Missing symbols are excluded rather than assigned made-up opens. A hung SDK call can be isolated in a daemon reader; it cannot be forcibly cancelled inside the process, but late results cannot alter already-returned decisions.

### 5.6 Live quotes and snapshots

The feed parses broker binary LTP packets, maps tokens to instruments, checks price validity and time bounds, and rejects non-increasing sequences/replayed timestamps within its current state. Accepted quote records include exchange and receipt timestamps.

Atomic JSON snapshots decouple feed processes from API readers and jobs:

- `.cache/live_quotes.json`
- `.cache/live_tick_bars.json`
- `.cache/live_fno_quotes.json`
- `.cache/live_fno_tick_bars.json`

Snapshots are not broker credentials or order instructions. A browser connection to the API is separate from the broker connection; a healthy broker feed can coexist with a broken browser WebSocket proxy, as an earlier incident demonstrated.

### 5.7 Tick count is not traded volume

LTP snapshots produce OHLC buckets and accepted-tick counts. They do not provide an authoritative exchange-volume series. In the F&O strategy, the volume-like weight used by the VWAP calculation and surge condition is tick count.

Consequently, the F&O “VWAP” is a **tick-count-weighted typical-price proxy**, and the surge condition measures quote/tick activity, not verified traded volume. This limits interpretation and is a material research improvement opportunity.

---

## 6. Equity research and strategy engines

### 6.1 Daily pivot framework

The system computes classic, Fibonacci, and Camarilla pivots from the previous session. Classic pivot examples are:

```text
P  = (previous high + previous low + previous close) / 3
R1 = 2P - previous low
S1 = 2P - previous high
R2 = P + (previous high - previous low)
S2 = P - (previous high - previous low)
```

Setup families include support bounces, resistance rejections, resistance breakouts, support breakdowns, and previous-session VWAP-level variants. Each configured family expands into a predefined set of target/ATR-stop combinations. The strategy checks geometry and the current open's relationship to the entry level.

### 6.2 Feature families

`src/pt/features/technical.py` and `market_structure.py` implement:

- Adjusted returns over 1, 3, 5, and 10 sessions.
- ATR14 and ATR-relative distances.
- Short/medium volatility and volatility ratios.
- Candle range, body, and close-location features.
- Volume change and average turnover/liquidity proxy.
- SMA20/SMA50 distance and slope.
- RSI14.
- EMA20/EMA50 distance, slope, and cross state.
- Confirmed swing-based HH/HL versus LH/LL structure.
- Break-of-structure and change-of-character proxies.
- Fair-value-gap and order-block distance proxies.
- Breakout/retest-level distance.
- Previous close and opening distances from pivot levels.
- Opening gap, opening zone, weekday, and bucketed entry time.
- NIFTY/BANKNIFTY returns, trend, volatility, India VIX, and relative strength.

These are numerical proxies on available candles. They do not identify institutional intent or prove that concepts such as order blocks have predictive value.

### 6.3 Leakage controls

Pre-open daily features are shifted to use sessions strictly before the decision date. Context joins use earlier dates rather than same-day closing information. Opening features may use the official open but not the same day's future high, low, close, or total volume.

Swing features use confirmation delays so a centered-window swing is not made available before its confirming bars exist. Tests examine leakage properties; they are not a blanket proof that every future feature addition is safe.

### 6.4 Current equity decision settings

| Setting | Current base value |
|---|---:|
| Minimum model probability | 0.50 |
| Minimum net expected profit | INR 0 |
| Minimum configured candidate/strategy R:R | 0.5 |
| Notional allocation per trade | INR 100,000 |
| Maximum open paper trades | 4 |
| Configured slippage | 3 basis points |
| Entry start | 09:20 IST |
| New-entry cutoff | 14:30 IST |
| Square-off target | 15:15 IST |

These are paper-learning settings. The earlier design used probability 0.70 and minimum expected net INR 100. Lowering thresholds increases observational opportunity, not proof of better performance.

### 6.5 Daily suggestions

A selected suggestion records entry rule, side, target, stop, quantity, R:R, expected gross/cost/net, probability and applicable uncertainty fields, net-if-win/net-if-loss, reason, feature drivers, validity interval, model version, frozen timestamp, and content hash.

Suggestions are frozen rather than edited after seeing the outcome. Entry-time modeling can restrict the valid window; the displayed probability is intended to be conservative across that window.

### 6.6 Intraday scalp engine

`src/pt/strategy/scalp.py` evaluates completed five-minute bars, not every tick for signal generation. Setup families include:

- Opening-range momentum breakout/breakdown with activity/volume confirmation.
- VWAP reclaim/rejection after consecutive bars on one side.
- Three-bar momentum bursts with breakout confirmation.

It uses prior-history ATR, breadth bias, capacity limits, a recent-loss throttle, quantity/R:R checks, and net-EV admission using an assumed probability of 0.55. Scalp probabilities are marked heuristic and must not be mixed into calibrated-model confidence statistics.

The current scalp creation path prevents repeated same-symbol/setup suggestions during that day. It does not implement the F&O 45-minute repeat policy for equities. Model version tags such as `scalp-live-v1` separate this cohort from daily ML suggestions.

### 6.7 Per-stock specialization

The system uses symbol inputs, categorical/context features, and per-symbol/setup performance gates. It is not 15 or 23 independent reasoning agents. Claims of fully independent specialist bots should be reserved for a future architecture that actually implements and validates them.

---

## 7. Paper execution and accounting

### 7.1 Lifecycle

```text
Candidate -> selected/frozen suggestion -> waiting paper trade
                                              |
                                  valid simulated trigger
                                              |
                                           entered
                                              |
                         target / stop / time exit -> final outcome

Waiting without an eligible trigger -> expired, or pending if data is insufficient
```

### 7.2 Equity execution paths

There are both bar-based and tick-based components:

- The bar broker processes eligible whole bars, respecting frozen/valid timestamps.
- The stricter live bar policy uses trade-through rather than a favorable price-touch assumption for limits and avoids favorable entry/target gap bonuses.
- The equity tick watcher runs inside the feed. It can enter waiting scalp limit trades on trade-through and observe exits for entered positions.
- Tick targets require trade-through; stops react to adverse observed prices. A large tick-jump sanity check is present.
- Conditional database updates guard against the bar resolver overwriting a trade already finalized by a tick path.
- The equity tick watcher stops acting at square-off; bar/final resolution remains important for completion.

A chart being tick-updated does not mean every strategy decision is tick-generated. Likewise, adding a tick watcher does not invalidate the need for candle completeness and final reconciliation.

### 7.3 Research versus forward execution

Historical resolution can fall back from five-minute to hourly to daily data. When target and stop occur inside the same unresolved candle, a conservative loss/ambiguity convention is used.

Strict forward evidence should not pool those coarse historical labels with current, timing-eligible, execution-policy-matched paper fills. Replay results are useful for development but are not a forward-live track record.

### 7.4 Futures execution

The F&O watcher reloads waiting/entered positions and reacts to fresh quotes:

- Buy entries trigger when observed LTP is at/above the signal entry; sells at/below.
- Before entry, an LTP already outside the stop-to-target interval expires the dead setup.
- Entry/exit fills apply adverse configured slippage.
- Exits react to target, stop, or the square-off time, subject to fresh quotes.
- Entry/exit transitions and event/outcome records are persisted.
- Conditional updates protect against repeated state transitions.

A fresh quote is needed even at square-off. If data is absent, the engine cannot honestly know an executable exit. A restart/day-rollover recovery audit is necessary for unresolved futures positions; the F&O watcher loads positions for its current day.

**Residual execution issue to audit:** The executed F&O watcher checks the pre-slippage LTP against target/stop before applying slippage. Unlike the shadow path, it does not explicitly recheck the slipped entry against the interval. Learning eligibility can exclude invalid entries, but excluding evidence is not the same as preventing the record from being created.

### 7.5 Accounting equations

For direction `d = +1` for long and `-1` for short:

```text
Gross P&L = d × (exit fill - entry fill) × quantity
Net P&L   = Gross P&L - total modeled transaction costs
```

Slippage is reflected in fill prices, not a promise that the real spread equals that amount.

A general probability-weighted two-outcome calculation is:

```text
Expected net = p × net_if_win + (1 - p) × net_if_loss
```

This formula differs from “profit if the target is hit.” The distinction is especially important for the current F&O `ev_net` field, described in Section 8.

### 7.6 Modeled equity charges

The active equity intraday fee profile in `config/costs.yaml` is dated 19 December 2026. It includes brokerage rules, sell-side STT, exchange transaction fee, IPFT, SEBI fee, buy-side stamp duty, and GST on the applicable fee components.

Configured examples include sell-side STT 0.025%, exchange fee 0.0030699%, IPFT 0.0000001%, stamp duty 0.003%, and GST 18%. Percentage units in this file differ from fractional rate fields in `config/fno.yaml`; confusing them would cause a 100-fold error.

Published-rate checking is not broker contract-note reconciliation. Rounding, discounts, penalties, DP charges where relevant, tax treatment, and future rate changes need separate review.

### 7.7 Why target-hit trades can be negative

Two distinct reasons have occurred:

1. A faulty historical fill entered after the move had already completed. Such entries should not have been accepted and are excluded from valid learning evidence.
2. A legitimate favorable price move was smaller than charges and slippage. For example, INR 150 gross minus INR 220 costs gives INR -70 net even if the target trigger fired.

The interface therefore exposes gross, costs, net, and trigger reason separately. “Target-hit rate” must never be presented as “net winning rate.”

---

## 8. Futures signal and admission pipeline

### 8.1 Configured paper settings

| Parameter | Value |
|---|---:|
| Simulated capital pool | INR 500,000 |
| Approximate margin fraction | 14% of notional |
| Maximum simultaneous waiting/entered admission capacity | 4 |
| Maximum lots per trade | 2 |
| Adverse slippage | 5 basis points per leg |
| Fresh quote limit | 15 seconds |
| Square-off target | 15:15 IST |
| Minimum strategy bars | 12 completed five-minute bars |
| Effective scan ATR readiness | At least 14 contiguous bars, subject to ATR validity |
| Opening range | First 6 five-minute bars from the true open |
| Surge multiplier | 1.5 |
| Stop / target distance | 0.5 ATR / 1.0 ATR |
| Long-only breadth threshold | At least 60% above open |
| Short-only breadth threshold | At most 40% above open |
| Recent throttle lookback / minimum | 15 outcomes / 5 observations |
| Same underlying/setup cooldown | 45 minutes |
| Per-underlying daily cap | 4 records |
| Signal validity | 15 minutes |

The margin model is an approximation, not broker SPAN/exposure/RMS validation. A configured INR 500,000 paper pool is not a recommendation or minimum requirement for real trading.

### 8.2 Setup families

`signal_for()` can produce:

- `fno_orb_break`: close above the actual opening range with surge confirmation.
- `fno_orb_break_dn`: close below the actual opening range with surge confirmation.
- `fno_vwap_reclaim`: cross from below the session weighted-price proxy with supporting recent structure.
- `fno_vwap_reject`: cross from above that proxy with supporting recent structure.

The regime decides whether buys, sells, or both are allowed. Stop/target geometry is ATR-based. Lot sizing allocates approximately `capital / max_open` per slot, divided by estimated per-lot margin, capped at two lots.

### 8.3 Admission sequence

A scan checks trading session and square-off, live feed availability, contract resolution, complete/fresh five-minute frames, contiguous ATR readiness, and actual opening-range presence.

It then considers capacity, one active underlying position, cooldown, daily cap, prior-day learned stats, recent eligible losses, recovery permission, and any active model's probability threshold. Decision-time features and context are frozen with admitted signals.

**Important implementation detail:** The scan currently applies the actual-opening-range guard before calling the strategy for every setup. Missing opening-range data can therefore block VWAP setups as well as ORB. It is not accurate to promise that VWAP will necessarily resume after any opening-data gap.

### 8.4 Current F&O probability and `ev_net` semantics

Without a promoted model, probability is the explicitly assumed 0.55. With a valid promoted model, a calibrated estimate of net-positive outcome is used for the model admission gate, currently at 0.60.

The current strategy `_check()` computes:

```text
Target-case net = favorable target move × quantity - target-case round-trip charges
```

It stores that quantity as `ev_net` and compares it with `min_ev`. It does **not** currently combine win probability, stop loss, expiry/time-exit distribution, and both outcome costs into a full expected-value estimate.

This is a material limitation. The field name and configuration comments imply more than the calculation establishes. It must be reconciled before using F&O EV for capital allocation or describing admission as probability-weighted positive expectancy.

### 8.5 Futures fee model

The F&O engine has its own `round_trip()` calculator using `config/fno.yaml`:

- INR 20 brokerage per executed leg.
- Sell-side STT fraction 0.0002, equivalent to 0.02%.
- Transaction fraction 0.0000173.
- SEBI fraction 0.000001.
- GST fraction 0.18 on the modeled applicable fee base.
- Buy-side stamp fraction 0.00002.

The generic `config/costs.yaml` futures section instead lists STT 0.05% and separately itemizes IPFT. These sources are inconsistent. This document does not decide which rate is currently legally/broker-applicable; authoritative dated verification and contract-note reconciliation are required. Accounting can reconcile perfectly against an incorrect configured rate, so arithmetic tests alone do not close this issue.

---

## 9. Futures candle persistence and continuity

### 9.1 Problem addressed

Previously, reconnecting created an empty quote book. Collected candles disappeared and warmup restarted. Late-start data could also be mistaken for the opening range, while missing intervals could be silently joined in indicators.

### 9.2 Current design

`FnoQuoteBook` uses an atomic current-session checkpoint with schema `fno-observed-minutes-v1`. Snapshot metadata includes session day, token mapping, observation boundary, partial minutes, restored bucket count, connected state, and accepted OHLC/tick-count buckets.

Restore requires matching day/contracts/tokens/schema and valid timestamps/prices/OHLC geometry. Old, corrupt, incompatible, or replayed data is not accepted as current evidence. Quote freshness and sequences are not restored as if they were new ticks.

A serialized heartbeat updates observation coverage. Disconnect clears live quotes while preserving valid candle history. Known interrupted minutes remain partial, including across restarts.

### 9.3 Completeness rules

- A five-minute strategy candle requires five observed, valid, nonpartial one-minute buckets.
- ATR requires a contiguous recent window.
- ORB needs the actual session-opening range.
- Session VWAP-proxy calculation requires uninterrupted opening-to-latest coverage.
- Stale checkpoint data cannot silently supply current scans.
- Missing intervals are not fabricated from neighboring prices.
- Tick-count weights are not silently combined with exchange-volume weights.

No-tick minutes are not proof of fully observed tradable prices. In illiquid contracts these conservative rules can substantially reduce opportunities.

### 9.4 Preparation and limitations

The F&O feed prepares five minutes before the regular open. This does not permit pre-open trades. Checkpointing saves observed data; it cannot recover market ticks never received during an outage.

This repair is F&O-specific. The equity quote book does not automatically gain the same versioned restart-persistence guarantees. An equity file containing old bars is not proof that the new F&O restore mechanism has passed a real reconnect test.

---

## 10. Learning, models, and promotion

### 10.1 Three different learning mechanisms

1. **Descriptive/behavioral filtering:** Per-symbol/setup averages and recent-loss throttles.
2. **Predictive modeling:** Fit and calibrate a probability model on eligible chronological observations.
3. **Research recovery:** Observe blocked setups separately and allow bounded probation only after sufficient fresh evidence.

These are not reinforcement learning, unrestricted self-modifying code, or guaranteed progressive intelligence. A model can be rejected or remain not ready for an extended period.

### 10.2 Equity modeling

The equity research stack uses LightGBM with time-ordered probability calibration, configured as isotonic calibration. Walk-forward development uses rolling historical training windows and later test blocks; configuration specifies three-year training and three-month test blocks. A six-month final test was part of earlier research, but it has already been viewed and cannot be reused as an untouched holdout.

Entry-time features improved earlier development metrics. Pooled training was accepted; recency weighting was rejected in the recorded improvement ladder. Those findings describe those experiments, not universal conclusions.

Daily lifecycle promotion includes calibration/Brier checks, fresh validation, cost-aware policy sample/session requirements, daily-cluster confidence, additional execution drag, drawdown limits, and incumbent comparison on a common unseen period when available.

A refit on all available data is not the same artifact as the one assessed on a held-out recipe-validation window. Metrics must identify which object was validated.

### 10.3 F&O eligibility

Learning requires a joined, internally consistent signal/trade/outcome with valid timing, positive quantity, a closed eligible status, triggered execution, accounting reconciliation, and entry inside the original stop/target interval.

Legacy records remain observable but are excluded from the current cohort if they lack matching decision-time learning features/settings/schema. No synthetic feature history is assigned to make old trades look trainable.

Current policy identity includes `fno-net-positive-v3-observed-coverage`. Changing settings or coverage semantics changes the experiment context and can reset eligible evidence availability.

### 10.4 Nightly F&O stats

The nightly job computes count, wins, total net, and average net for `(underlying, setup)` and global per-setup cells. Descriptive `fno_stats` rows are not used as an unversioned mutable admission cache.

The job stores a context-keyed stats snapshot inside the model record even if model fitting is not ready. Scans consume only compatible snapshots from before the current IST date. Same-day outcomes can affect the reactive throttle, but are not allowed to masquerade as a prior-day frozen model/stats snapshot.

### 10.5 F&O model algorithm and label

The current F&O classifier is regularized logistic regression over dictionary/vectorized decision features, followed by a logistic calibration model. It is not the equity LightGBM model.

Features include underlying, setup, side, breadth bias, hour, stop percentage, and reward/risk geometry. The label is **net-positive after configured costs**, not simply target-before-stop.

The stored inference artifact is JSON containing weights, intercept, calibration slope/intercept, threshold, and exact context. Heavy training imports are delayed until the nightly fitting path.

### 10.6 Exact F&O minimum evidence and gates

| Requirement | Current implementation |
|---|---|
| Distinct observed eligible sessions | At least 35 |
| Validation block | Last 10 observed sessions |
| Calibration block | Previous 5 observed sessions |
| Training block | Earlier observed sessions |
| Minimum observations | Training 100; calibration 30; validation 50 |
| Class balance minimum | At least 10 positive and 10 nonpositive in each block |
| Model admission threshold | 0.60 |
| Brier | Better than training-prior baseline on validation |
| Expected calibration error | At most 0.10 |
| Selected validation observations | At least 30 |
| Selected validation sessions | At least 5 |
| Daily-cluster bootstrap | Lower confidence bound on mean selected daily net above zero |
| Policy comparison | Selected total net at least validation-all total net |
| Calibration slope | Positive |
| Incumbent | No worse Brier and no lower selected net on a common unseen window |
| Recency | Latest eligible validation session must match the learning date |
| Inference activation | Later date only, with compatible timestamps/context |
| Inference expiration | Seven calendar days |

The daily bootstrap uses 2,000 resamples of whole validation-day totals. Resampling days is preferable to pretending every correlated trade variant is independent, but a short validation period still has substantial uncertainty.

The F&O model gate uses configured-cost net outcomes; the separate shadow recovery process adds an extra execution-drag stress. Do not attribute every equity or shadow gate to the F&O classifier itself.

### 10.7 Honest non-ready behavior

Typical reasons include insufficient sessions, insufficient split/class samples, missing latest validation session, failed calibration/economic gates, or insufficient common incumbent comparison window.

A non-ready model leaves the existing paper rules active; it is not replaced by an invented confident forecast. Because at least 35 eligible observed sessions are required, a single January learning month alone may not satisfy readiness. A calendar deadline cannot override evidence requirements.

### 10.8 Selection bias remains

Equity candidate labeling broadens observation beyond selected suggestions. F&O executed-paper ML, however, is trained on admitted, eligible paper executions. Its code explicitly records that selection bias remains. Shadow observations are intentionally not mixed into this training population.

A future unbiased research dataset requires a deliberate capture/label policy, not simply adding shadow rows to the same training query.

---

## 11. Shadow research and bounded recovery

### 11.1 Purpose

A losing setup blocked indefinitely would stop generating new executed-paper outcomes. Shadow research answers whether its later behavior improves without contaminating actual paper results or removing operational gates.

### 11.2 Capture and simulation

The scan captures fresh, strategy-qualified opportunities into `fno_shadow`, including blocked opportunities and some admitted references. It does not simulate every possible price level or arbitrary strategy.

Each record freezes policy/settings, source candle, features, entry/stop/target, quantity, contract, and block reason. Candidate keys avoid duplicate source-bucket captures. One active scenario per underlying and cooldown constrain correlated duplication.

An independent worker advances scenarios using fresh exchange/receipt timestamps. Missing quote coverage becomes incomplete rather than an invented favorable exit. The shadow entry path checks both observed and slipped price geometry.

### 11.3 Recovery criteria

The current recovery policy is `shadow-tick-recovery-v2-observed-coverage`. Requirements include:

- At least 20 closed scenarios across five sessions.
- Recent evidence from the most recent 30 closes within the configured 30-day window.
- No incomplete/pending captures contaminating that evidence window.
- Matching current settings and policy.
- A closed outcome from the assessment session.
- Only evidence after the latest eligible nonpositive paper outcome.
- Positive whole-day-bootstrap net after an additional one basis point per leg.
- Later-day activation and seven-calendar-day approval expiry.

### 11.4 Bounded probation

Approval can bypass only learned stats/throttle rejection. It cannot bypass capacity, operational limits, position restrictions, or the promoted probability-model gate.

There is at most one paper attempt per underlying/setup/day. A row lock claims that attempt in the transaction that admits the trade. A new eligible nonpositive paper result revokes approval.

### 11.5 Why shadow profit is not earned profit

Shadow trades are hypothetical alternative observations. They are excluded from actual paper trade counts, actual P&L, and executed-paper ML fitting. Even actual paper P&L is not real cash profit; adding shadow results to it would be a second layer of misrepresentation.

---

## 12. Database and audit design

### 12.1 Main database entities

| Table/entity | Purpose |
|---|---|
| `ingestion_runs` | Provider ingestion attempt and metadata |
| `price_bars_raw` | Versioned raw bars |
| `price_bars` view | Latest observed price version |
| `corporate_actions` | Splits/bonuses/dividends |
| `data_quality_issues` | Validation findings |
| `trading_calendar` | Session schedule and overrides |
| `model_versions` | Equity model metadata/artifacts/status |
| `daily_candidates` | Possible strategy decisions and frozen features |
| `candidate_outcomes` | Candidate resolution labels |
| `suggestions` | Selected immutable trade instructions for simulation |
| `day_decisions` | Trade/no-trade decisions and reasons |
| `paper_trades` | Simulated lifecycle and realized accounting |
| `trade_events` | Entry/exit/state-change audit events |
| `mistakes` | Outcome analysis and contextual tags |
| `job_runs` | Scheduling/idempotency/failure audit |
| `alembic_version` | Main schema revision |

### 12.2 Futures database entities

| Table | Purpose |
|---|---|
| `fno_signals` | Decision levels, lots, features, contract, probability source, context |
| `fno_trades` | Waiting/entered/final paper states and accounting |
| `fno_events` | State-transition audit |
| `fno_outcomes` | Triggered/nontriggered outcomes |
| `fno_stats` | Derived descriptive per-setup statistics |
| `fno_models` | Artifacts, metrics, frozen stats context, readiness/promotion |
| `fno_shadow` | Separate hypothetical scenarios and outcomes |
| `fno_recovery` | Recovery approval, evidence, expiry/attempt tracking |

### 12.3 Immutability and provenance

Main raw bars and equity suggestions have database-level immutability protections. Do not assume identical triggers protect every F&O table; frozen F&O decision semantics are primarily enforced by application paths at this baseline.

Accounting metadata preserves the relationship between execution fill prices, configured costs, protocol/version, and displayed totals. Historical reporting can expose original prices alongside accounting-derived values rather than secretly rewriting old records.

### 12.4 Cohorts

A cohort identifies compatible evidence: engine, model, execution policy, fee version, settings, and coverage semantics. Historical, legacy, excluded, shadow, and current-policy cohorts must be separately visible.

A public-configuration protocol fingerprint is an experiment identifier, not proof that a trade was executable or that an administrator could never tamper with a database.

---

## 13. Dashboard and API

### 13.1 Pages

| Route | Purpose |
|---|---|
| `/` | Market overview, results, status |
| `/suggestions` | Selected suggestions and explanation |
| `/charts` | Equity charts, levels, date and timeframe selection |
| `/fno` | Futures quotes/charts, positions, paper logs, learning and shadow status |
| `/trades` | Equity trade history, filters, CSV |
| `/performance` | Net metrics, drawdown, engine/cohort comparisons |
| `/accuracy` | Probability/calibration analysis |
| `/mistakes` | Mistake tags and contextual patterns |
| `/models` | Model history and status |
| `/system` | Operational health |
| `/readiness` | Evidence/readiness checks |
| `/login` | Authentication |

The interface supports theme and responsive presentation. Its purpose is to expose state, not conceal abstention or negative outcomes.

### 13.2 Futures trade logs

The F&O page separates today's IST-session trades from all-time history. Pagination uses 15 rows per page in the UI. Gross, costs, and net are separate columns, with periodic refresh. API pagination uses bounded `limit` and `offset`.

The page also exposes model not-ready/active status, shadow/recovery information, saved-session context, restored bucket count, and interrupted-minute disclosure.

### 13.3 Chart semantics

Live one-minute candles are built from received ticks; larger display timeframes aggregate available buckets. Chart timeframe choice is a visualization choice, not a claim that a different strategy runs on every selected timeframe.

Historical equity data is often stored at five-minute granularity. It cannot provide genuine historical one-minute detail that was never acquired. Missing/interrupted F&O buckets must not be drawn as complete observations.

Saved candles can be shown while the feed is disconnected. A saved chart does not imply fresh quotes or current entry readiness.

### 13.4 HTTP endpoints

Main read endpoints include `/api/overview`, `/api/suggestions`, `/api/trades`, `/api/trades.csv`, `/api/performance`, `/api/calibration`, `/api/mistakes`, `/api/models`, `/api/health`, `/api/readiness`, and `/api/chart/{symbol}`.

Futures endpoints include `/api/fno/overview` and `/api/fno/trades`. Login/logout are authentication mutations; the trading dashboard API does not expose order placement. `/api/ping` is an unauthenticated lightweight reachability check, not a comprehensive health attestation.

### 13.5 Streaming

Authenticated WebSocket routes are `/ws/quotes`, `/ws/live` (equity live state), and `/ws/fno/live`. These distribute snapshots/positions to the browser, generally on approximately one-second loops.

Nginx must forward WebSocket Upgrade/Connection headers. Both the HTTP and TLS-facing effective configuration matter. An HTTP 200 response does not verify WebSocket operation.

---

## 14. Daily automation and reliability

### 14.1 Configured schedule

The source schedule in `deploy/systemd/timers.txt` is:

| IST time | Job | Role |
|---|---|---|
| 08:30, weekdays | `premarket` | Refresh/recover data, resolve backlog, model lifecycle |
| Before regular open | F&O feed preparation | Prepare connection approximately five minutes early |
| 09:22, weekdays | `open` | Validate official opening inputs and freeze daily decisions |
| Each minute during scheduled daytime hours, second 10 | `intraday` | Equity intraday processing/scalp evaluation |
| Each minute during scheduled daytime hours, second 40 | `fno-scan` | Futures signal/admission scan |
| 16:05, weekdays | `postmarket` | Full-session ingestion, resolution, labels, mistakes/reporting |
| 16:20, weekdays | `fno-learn` | Futures stats, model attempt, recovery assessment |
| 23:00 daily | `backup` | Main configured database dump and rotation |
| Every 30 minutes, scheduled 07:00–23:30 range | `health` | Freshness/job/backlog checks and changed-state alerts |

Scheduled hours are broader than trading permission; jobs apply their own session/calendar guards. Persistent timers may run missed work after restart where configured. Continuous feed services manage session behavior internally.

### 14.2 Job idempotency and concurrency

The main runner records idempotency keys, run mode, date/slot, status, and timing. MySQL advisory locks serialize job/mode execution. Orphan recovery occurs only after exclusive lock acquisition. SIGTERM is recorded where handled; SIGKILL cannot be intercepted and needs later recovery.

F&O scan idempotency also depends on its current waiting/entered state, cooldown, limits, and captured keys. Do not assume every CLI subcommand automatically has every main-runner guarantee.

### 14.3 Backlog recovery

Equity premarket/postmarket paths revisit unresolved days using bounded rotation, with a default limit of 20 days per recovery invocation and a persisted cursor. Per-day locks prevent competing finalization.

Missing data leaves outcomes pending. Input-only incompleteness is reported without creating an uncontrolled systemd restart storm. This recovery coverage must not be assumed to exist identically for futures.

### 14.4 Resource and failure controls

Systemd units use a dedicated user, process restart policies, memory/CPU caps, and filesystem restrictions. Intraday/health/F&O-scan overrides prevent the generic start-limit policy from blocking legitimate minute-by-minute operation.

Prior incidents showed that feed instrument-master parsing could exceed earlier memory caps. Resource headroom must be measured under market-open load and training load; an idle process is not a representative stress test.

### 14.5 Alerts and observability

Logs, job records, scan skip reasons, model reasons, data-quality issues, and Telegram integration provide several diagnostic views. Alert delivery depends on configured credentials and successful connectivity. Health alerts are designed to notify on changed problem sets rather than repeat identical warnings every cycle.

The main health report focuses strongly on equity jobs/data. Dedicated F&O end-to-end checks are still necessary even when the main health response says `ok: true`.

---

## 15. Security design and limitations

### 15.1 Threat model

Relevant risks include unauthorized dashboard access, credential leakage, exposed database traffic, tampered artifacts/configuration, stale/replayed market data, accidental real-order enablement, service exhaustion, dependency compromise, and interference with other applications sharing the VPS.

Paper-only architecture reduces direct order-placement risk but does not remove data, account, operational, or infrastructure risk.

### 15.2 Implemented controls

| Area | Control and scope |
|---|---|
| Trading safety | Paper-only configuration validation and `assert_paper_only()` guards |
| Secrets | Gitignored `.env`, secret-aware settings fields, deployment permissions, no secret values in snapshots |
| Dashboard login | Configured username/password with constant-time comparison |
| Sessions | HMAC-signed 12-hour cookie; HttpOnly, SameSite=Strict, Secure in live mode |
| Brute-force resistance | Five failed logins per IP in 15 minutes trigger lockout; Nginx login rate limit |
| Headers | Content-type sniffing prevention, framing denial, referrer policy, API no-store behavior |
| API exposure | No public order API; production API docs disabled |
| Transport | HTTPS reverse proxy; broker WebSocket TLS verification |
| Network layout | API bound to loopback behind Nginx |
| OS isolation | `ptapp`, NoNewPrivileges, PrivateTmp, ProtectSystem, ProtectHome, scoped writable paths |
| SSH | Previously applied key-only access hardening and fail2ban configuration |
| Database | Application user scoped to project databases rather than unrelated applications |
| Supply chain | Versioned dependencies; avoid newly published/unbounded dependency additions |
| Data integrity | Schema/token/date/geometry checks, freshness/sequence guards, atomic snapshots |

### 15.3 What must not be overstated

- A signed cookie is not an encrypted cookie and not a per-session server-side revocation system.
- Login lockout state is in process memory and resets on restart; it is not a distributed identity service.
- Browser authentication does not imply MFA, RBAC, independent users, or a formal security audit.
- Hiding API documentation is not authorization.
- A read-only dashboard API can use database credentials with broader privileges; there is no demonstrated separate read-only API database principal here.
- SSH hardening previously applied is not evidence that every present firewall rule is correct today.
- Systemd sandboxing is useful defense in depth, not isolation equivalent to a separate host.
- Brokers' market-data permissions and order-related permissions need independent account-side review even though this code places no orders.

### 15.4 Database transport risk

The README historically records MariaDB listening publicly without SSL. The live overlay also documents public-address database access. This documentation task has not re-audited current database binding/TLS/firewall state.

For any remote developer database connection, require verification of encrypted transport or a controlled SSH tunnel/private network and narrow source restrictions. Do not treat web HTTPS as encryption for the separate database connection. Localhost/public-address account matching needs care because MariaDB host-specific users can change which account authenticates.

### 15.5 Required security follow-up

- Inventory and rotate secrets through an approved secure process.
- Confirm broker credentials are never logged or included in reports/backups intended for sharing.
- Verify database TLS/tunnel/binding/firewall and per-database grants.
- Review session parsing, logout/revocation expectations, WebSocket origin/session lifetime, and proxy trust boundaries.
- Add dependency vulnerability review and restore/access drills.
- Review audit retention, backup confidentiality, and encryption/offsite storage policy.
- Keep infrastructure host addresses and operational identifiers out of public copies when unnecessary.

No credentials or secret values are included in this document.

---

## 16. Deployment, backup, and recovery

### 16.1 Deployment design

`deploy/push.ps1` deploys committed code rather than arbitrary local files. It checks native command exit codes, refuses dirty/untracked working trees, prepares the live environment, transfers an archive, and records `.deploy-commit`.

Quiescing stops this application's timers, waits for active jobs, and then stops feed/API services. Timeout handling can restore timers and abort rather than killing an active job. The process is scoped to this project, not other VPS applications.

Previous code is backed up; a deployment manifest removes stale tracked assets/modules. Setup installs environment/service configuration, applies main migrations, checks Nginx, and restarts the app. Failure after quiescing can leave timers stopped intentionally; operators must check actual status instead of assuming recovery occurred automatically.

### 16.2 F&O schema sequencing

`pt db fno-upgrade` creates missing F&O tables additively. It does not create/grant the database itself and does not automatically migrate existing columns as a full Alembic revision system would.

Safe future sequencing is: quiesce consumers, back up both relevant databases, install code, apply main migrations and additive F&O upgrade, then restart consumers and verify. The last recorded deployment ran the F&O additive upgrade after the main push; that history is not a reason to repeat a potential consumer-before-schema window.

### 16.3 Last recorded deployment evidence

The prior session recorded deployment of `a436e20` on 30 December 2026, approximately 21:22 IST. Evidence included the deployed-commit marker, active API/equity/futures services, no failed project units, successful main health report, provider probes, and a completed open/final dry run.

F&O missing tables were then created using the additive command. The session was after market close, so disconnected market feeds were expected.

**Not proven by that session:** new-schema F&O market-open reception, actual same-session F&O reconnect restoration, live shadow coverage, or next-day nightly learning under the deployed version. The F&O snapshot was empty/unversioned after the offmarket start. A successful old equity snapshot does not prove the F&O persistence repair.

### 16.4 Backup scope

The main `backup()` function dumps `s.db_name`, gzips the output, includes routines/triggers, uses a restricted temporary credentials file, and rotates matching backups after 14 days.

It does not explicitly enumerate both `paper_trading` and `paper_trading_fo`. Therefore the existing standard backup command must not be described as verified F&O backup coverage. Separate F&O backup inclusion and restore testing are high-priority follow-up tasks.

Code archives exclude sensitive/runtime directories such as `.env`, `.venv`, and `.cache`. A code backup is not a complete disaster-recovery backup of databases, secrets, model files, and live checkpoints.

### 16.5 Rollback and disaster recovery

A rollback plan should identify:

1. Previous known-good code archive and commit.
2. Compatible schema and data expectations.
3. Safe pause/restart sequence.
4. Valid database backup for both subsystems.
5. Required model artifacts/configuration.
6. Secret restoration through a secure channel.
7. Snapshot compatibility rules.
8. Post-restore accounting and duplicate-processing checks.

An additive schema change is often easier to roll back at the code layer, but compatibility still needs testing. Backups are not proven useful until restored successfully in isolation.

---

## 17. Verification and testing

### 17.1 Test layers

- Unit tests: deterministic functions, costs, features, labels, configuration, and safety.
- Synthetic integration tests: quote packets, fake clocks, provider failures, watcher lifecycles.
- Isolated-database tests: F&O shadow/models/state behavior using test storage.
- Optional live-database tests: enabled explicitly with `PT_TEST_DB=1`.
- Optional network tests: enabled explicitly with `PT_TEST_NETWORK=1`.
- Frontend build/type checking: TypeScript/Vite production build.
- VPS verification: services, timers, model loading, provider reachability, snapshots, health, memory, and selected dry-run paths.

### 17.2 Regression areas

| Test files | Main concern |
|---|---|
| `test_safety.py`, `test_config.py` | Paper-only boundaries and settings |
| `test_calendar.py`, `test_validation.py`, `test_bars_and_ingest.py` | Session/data handling |
| `test_yfinance_provider.py`, `test_angel_provider.py` | Provider adaptation |
| `test_costs.py`, `test_resolve.py` | Charges and outcome mechanics |
| `test_setups_and_daily.py`, `test_suggest.py`, `test_leakage.py` | Candidate generation, probability decisions, chronology |
| `test_db_immutability.py`, `test_paper_lifecycle_db.py` | Database protections/lifecycle |
| `test_phase4.py`, `test_training_reliability.py` | Jobs, locks, failure recovery |
| `test_scalp.py`, `test_tick_watcher.py`, `test_tick_bars.py` | Scalp/tick/candle behavior |
| `test_live_feed.py`, `test_opening_data.py` | Freshness, coverage, official open |
| `test_execution_reporting.py`, `test_timing_reporting.py` | Accounting and reporting cohorts |
| `test_promotion_evidence.py` | Promotion/readiness/backlog evidence |
| `test_fno.py`, `test_fno_ml.py` | Futures strategy, accounting eligibility, chronological models |
| `test_fno_shadow.py`, `test_fno_persistence.py` | Shadow separation/recovery and restart continuity |
| `test_api.py` | API behavior |

### 17.3 Recorded baseline verification

The completed repair batch was previously reported with **321 tests passed and five skipped**, focused F&O tests **68 passed**, Ruff clean, and frontend build successful. These are software verification results from that baseline, not real-execution or profitability validation.

The documentation-time full-suite rerun on 31 December 2026 also completed successfully: **321 passed, five skipped in 20.34 seconds**, using `.venv/Scripts/python -m pytest tests`. No new lint/build run was needed for this Markdown-only change; the Ruff/frontend results above are historical baseline results. Optional database/network tests that remain skipped must not be described as having passed.

### 17.4 Essential live acceptance checks

- Correct deployed commit and compatible F&O tables.
- All project units healthy; no repeated restart/start-limit failures.
- Configured/resolved/subscribed/fresh/ready instrument counts reconciled.
- Quotes fresh by exchange and receipt time.
- New F&O schema checkpoint produced during the current session.
- Actual opening range and complete ATR coverage retained.
- Controlled same-session reconnect test preserves valid candles and marks outages.
- No guessed fills on gaps or stale snapshots.
- Gross/cost/net reconciliation and fee schedule audit.
- Shadow results remain separate; incomplete scenarios cannot approve recovery.
- Nightly job stores correct not-ready/promoted status and later-day activation.
- Resources measured at open, reconnect, scans, and training.
- Authenticated browser WebSockets work through HTTPS.

No test suite can certify that there are zero unknown bugs. Verification should state exactly what was exercised and what remains unobserved.

---

## 18. Research findings and implementation history

### 18.1 Initial research

The project began with HDFCBANK and INFY, pivot setups, historical labeling, explicit costs, and calibrated probability estimation. Later phases added pooled training, entry-time features, frozen suggestions, automation, dashboarding, live data, expanded symbols, tick observation, and the separate futures subsystem.

### 18.2 Historical quantitative findings

The November Phase 2 report records a final-period AUC approximately 0.732 and Brier score 0.1412 versus 0.1561 for its baseline. Nevertheless, the high-probability/cost-aware policy admitted no qualifying trades in that final period. Blindly taking every historical trigger produced substantial losses after costs.

The Phase 3 development ladder recorded AUC improving from 0.719 to 0.754 and Brier from 0.1490 to 0.1433 after adding entry-time information. A six-month replay produced seven suggestions, six expiries, and only one filled winning trade. That is insufficient evidence of profitability.

These are historical experimental results for older policies/universes, not current production performance. The earlier holdout was viewed during development; forward paper evidence is the cleaner subsequent test.

### 18.3 Important operational repairs

- Feed memory limits were adjusted after market-open loading pressure.
- Binary parsing was corrected to accept NFO exchange packets rather than only equity packets.
- WebSocket proxy headers were repaired.
- Equity chart live-mode selection was decoupled from a stale stored daily-session date.
- Futures dead-setup fills and stale quote exits were addressed.
- Reporting separated gross, costs, net, target hits, and eligible evidence.
- Training memory, job locking, retry, and opening-input behavior were hardened.

### 18.4 Latest five-commit batch

| Commit | Change | Purpose |
|---|---|---|
| `65ef5d5` | Today's/all-time paginated F&O logs | Clear current versus historical records |
| `33c882a` | Exclude invalid fills from learning | Prevent known faulty evidence affecting gates |
| `a4ab419` | Chronological F&O calibrated model pipeline | Replace unsupported probability claims with gated evidence |
| `e180a36` | Separate shadow research and bounded probation | Observe blocked setups without mixing P&L |
| `a436e20` | Validated F&O candle persistence | Preserve observed history without fabricating gaps |

### 18.5 Historical losses remain informative

A previous futures day included both valid losing trades and invalid historical fills. Preserving the recorded ledger while excluding invalid evidence is intentional. Deleting losses would corrupt the research story; treating known bugs as clean strategy evidence would corrupt learning.

---

## 19. Known limitations and priority audit register

The following register is part of the project's honest technical status. It is not a list of fixes completed by writing this document.

| Priority | Issue | Consequence | Required follow-up |
|---|---|---|---|
| High | F&O fee sources disagree | Net results and model labels may be biased | Verify dated authoritative rates; reconcile both calculators and actual applicable charges |
| High | F&O `ev_net` is target-case net, not full EV | Admission can appear more economically justified than it is | Implement/test probability-weighted outcome economics and rename historical fields transparently |
| High | Standard backup names only main DB | Futures evidence may lack verified recovery coverage | Include F&O explicitly and perform isolated restores |
| High | Real new-schema F&O restart acceptance remains unobserved in last deployment report | Local tests may miss operational behavior | Market-session continuity and resource audit |
| High | Cached futures expiry validation is bypassed by `or True` | Age-valid cache can retain invalid contracts | Correct predicate; test date rollover, expiry, corrupt cache, missing mapping |
| High | Slipped executed F&O entry not explicitly revalidated against target/stop | Invalid post-slippage fill may still be recorded | Align execution with shadow geometry tests |
| High | Unresolved futures positions across outages/day rollover | Current-day watcher may not settle prior-day records | Explicit pending-position health and deterministic recovery design |
| High | Database transport exposure historically documented | Remote connection confidentiality/access risk | Re-audit TLS/tunnel/binding/firewall/grants |
| Medium | Tick-count VWAP/surge proxy | Strategy differs from traded-volume interpretation | Acquire trustworthy volume/depth and compare as a new cohort |
| Medium | Main health is not complete F&O health | Green main health can hide futures issues | Dedicated futures freshness, position, learning, shadow checks |
| Medium | Equity and F&O naive timestamp conventions differ | Cross-system date/chronology errors | Define explicit UTC/IST contracts and migration tests |
| Medium | F&O opening guard applies globally | Missing open can block all strategies | Keep conservative behavior or design/test setup-specific readiness |
| Medium | Static universe with unresolved configured names | Coverage differs from expected count | Explain each missing symbol; validate instrument changes daily |
| Medium | Shared credentials/infrastructure | Logical separation is not strong tenant isolation | Review least privilege and independent service/database roles |
| Medium | F&O table creation is additive, not full schema evolution | Future changed columns need controlled migration | Add revisioned migration process before structural changes |
| Research | Selected executed-paper ML population | Selection bias remains | Explicit counterfactual labeling/capture protocol with separate validation |
| Research | Multiple strategy comparisons | False discovery/overfitting | Experiment registry, frozen hypotheses, unseen evaluation |
| Research | Spread/queue/partial fills/market impact not validated | Paper profits may not be executable | Quote/depth measurement and execution realism audit |
| Research | Short and changing cohorts | Apparent gains may be noise | More clean independent sessions and regime coverage |
| Research | No integrated cross-engine portfolio risk proof | Shared real capital could be overcommitted | Portfolio-level exposure/margin/correlation controls before any real integration |

Other limitations include provider outages/rate limits, corporate-action revisions, correlation across symbols, imperfect labels at coarse resolution, changing fee regimes, lack of a demonstrated independent security audit, and no guaranteed out-of-band monitoring when the VPS itself fails.

---

## 20. Forward research and development roadmap

### Stage A: Close correctness and operational audit gaps

**Goal:** Ensure that the system measures what it claims to measure.

- Reconcile futures fee models and unit conventions.
- Correct EV terminology/calculation and validate stop/target/slippage geometry.
- Correct contract-cache validity checks and reconcile configured/resolved counts.
- Add F&O backup/restore coverage and schema sequencing.
- Audit prior-day futures position recovery and dedicated health.
- Validate new-schema candle persistence in a real session/reconnect.
- Review timestamp semantics and database security.

**Exit criteria:** Regression tests for each repair, clear separate commits, successful isolated restore, current-session acceptance evidence, no unresolved high-severity correctness issues.

### Stage B: Build a trustworthy forward evidence ledger

- Keep January and later sessions strictly paper-only.
- Record daily feed uptime, quote age, partial minutes, ready symbols, scan decisions, skip reasons, paper fills, excluded evidence, and unresolved positions.
- Preserve per-engine/policy/model/fee cohorts.
- Publish daily and weekly reports with confidence intervals and adverse execution stress.
- Track no-trade days as valid outcomes, not failures to manufacture profit.

**Exit criteria:** Sufficient clean independent sessions and samples under one stable protocol, not simply reaching a date.

### Stage C: Expand research without contaminating evaluation

- Register each strategy hypothesis and parameter range before scoring it.
- Separate exploratory research, calibration, validation, and untouched future observation.
- Compare actual volume-based signals against the tick-count proxy.
- Evaluate sector, time-of-day, volatility, and event-regime robustness.
- Test per-stock specialization only where sample size supports it; otherwise use pooled/hierarchical approaches.
- Track every attempted variant, not only winners.
- Run champion/challenger comparisons on common future windows.

**Exit criteria:** Replicated cost-adjusted improvement beyond noise and extra execution drag, without excessive drawdown or hidden selection effects.

### Stage D: Improve paper execution realism

- Measure bid/ask spreads, available depth, latency, and adverse movement after triggers.
- Stress delayed entries, spread widening, gaps, partial fills, and rejected/unavailable execution.
- Compare paper fill assumptions against observable market quotes.
- Add portfolio-level concentration/correlation, turnover, margin, and loss-budget analysis.

**Exit criteria:** A documented execution model with measured error bounds and conservative sensitivity analysis. No paper readiness badge should substitute for this work.

### Stage E: Stronger operations and security

- Dedicated monitoring independent of the trading VPS.
- Proven restores for both databases and required artifacts.
- Narrow database access and explicit backup confidentiality.
- More comprehensive API/WebSocket/security tests.
- Dependency and infrastructure patch process.
- Tested maintenance windows, rollback, and schema compatibility.

### Stage F: Optional future real-money project, not part of current build

Only after independent evidence and owner approval, consider a separately scoped real-order architecture. It would require current broker/exchange/regulatory review, order-state reconciliation, duplicate-order prevention, position synchronization, rejection/partial-fill handling, capital/risk controls, kill switches, secure credentials, and supervised operation.

Real trading cannot be enabled by flipping the existing flag. Options support would also be a separate major research and engineering scope.

### Research governance

For each change: state the problem, define the hypothesis, implement one repair, test it, record results, commit separately, and deploy an approved batch. Keep failed experiments and rejected models. Do not change risk controls merely to hit an income target.

---

## 21. Capital, returns, and real-money readiness

### 21.1 No supported profit forecast yet

The current evidence does not support a credible forecast of daily income, a monthly return percentage, or how much an account will grow over six months. More capital does not transform negative expectancy into positive expectancy; it can simply enlarge losses.

Earlier conversational figures such as sustained 5–15% monthly returns, specific six-month growth probabilities, or a fixed month when income would reach INR 50,000 were illustrative/speculative and should **not** be treated as measured project results, reliable forecasts, or commitments. They are not adopted by this research document.

Likewise, a particular stock-futures margin or “minimum capital” cannot be quoted reliably without current contract, lot size, broker margin/RMS, exposure, and loss-budget information.

### 21.2 Correct way to reason about income

For an already validated strategy, the arithmetic relation is:

```text
Average monthly net profit = deployed capital × realized average monthly net return
```

But the return input is unknown here and varies; the relation is not a guarantee or a method for choosing leverage. A fixed INR 50,000 monthly requirement may be incompatible with the strategy and available capital.

Capital adequacy must include margin, adverse gaps, drawdown tolerance, liquidity, operating costs, and the possibility of losing the allocation. Futures lot constraints make “start tiny” substantially less flexible than cash equities.

### 21.3 Why learning does not compound automatically

Model quality is not account balance. It does not increase by a fixed percentage every month. New data can show that a strategy is worse than previously thought, invalidate a model, or leave readiness unchanged.

Compounding account returns assumes profits actually occur and are retained. It does not create those returns. Withdrawing income reduces reinvestment; leverage magnifies both favorable and adverse outcomes.

### 21.4 February 1 is a review date, not permission

The intended January paper phase can accumulate observations. It does not guarantee enough eligible evidence for the F&O 35-session model requirement or execution readiness.

At any review date, assess:

- Positive net expectancy with uncertainty after verified fees.
- Robustness across independent sessions and regimes.
- Drawdown and tail-loss behavior compatible with the owner's finances.
- Calibration and economic policy performance.
- Execution realism and data continuity.
- No unresolved material operational/security issues.
- Separate readiness per strategy and subsystem.

The equity dashboard's configured evidence thresholds include 14 calendar days, 100 trades, 20 trading days, maximum drawdown INR 10,000, and maximum calibration error 0.05. These are minimum software checklist settings, not independent proof of sufficient statistical power or permission to use real funds. The forward-evidence logic additionally separates engine/model/policy cohorts, checks timing/accounting/protocol compatibility, and excludes unresolved sessions. Executable readiness remains distinct from paper-evidence sufficiency because spread, queues, and partial fills are not validated.

If the evidence is inadequate, continue paper research or stop the strategy. A deadline or income need cannot be used as a statistical promotion criterion.

---

## 22. Reproducibility and operator guide

### 22.1 Local environment

Use the existing Python virtual environment. Do not run scheduled live jobs from the development laptop; the VPS is the designated live runner.

```powershell
.\.venv\Scripts\python -m pytest tests
.\.venv\Scripts\ruff check src tests scripts
```

From `dashboard/`:

```powershell
npm run build
```

Optional live-database/network test flags must be enabled deliberately. Do not confuse a mocked test pass with a successful live database write or market connection.

### 22.2 Configuration inventory

| File | Role |
|---|---|
| `.env` | Secret/environment values; never share |
| `.env.example` | Variable template, not real credentials |
| `config/settings.yaml` | Base market/data/equity/model settings |
| `config/settings.local.yaml` | Local overrides |
| `config/settings.live.yaml` | VPS live-data/paper overrides |
| `config/costs.yaml` | General segment fee configuration and verification notes |
| `config/fno.yaml` | Independent futures universe/paper/strategy/cost settings |
| `config/holidays.yaml` | Calendar exceptions |
| `pyproject.toml` | Python package/dependency/test/lint settings |
| `dashboard/package.json` | Frontend scripts and dependencies |
| `deploy/systemd/timers.txt` | Source schedule |

Environment-specific settings deep-merge into the base. Model context can depend on settings, so a configuration edit may intentionally invalidate an older model/cohort.

### 22.3 CLI inventory

| Group | Commands and scope |
|---|---|
| Database | `pt db bootstrap`, `upgrade`, `check` |
| F&O database | `pt db fno-init`, `fno-upgrade` |
| Data | `pt data calendar`, `download`, `validate` |
| Models | `pt model experiment`, `train` |
| Daily jobs | `pt job premarket`, `open`, `intraday`, `postmarket` |
| Feed jobs | `pt job feed`, `fno-feed` |
| F&O jobs | `pt job fno-scan`, `fno-learn` |
| Maintenance | `pt job backup`, `health`, `unit-failed`, `alert-test` |
| Dashboard | `pt dashboard` |
| Research replay | `pt replay run`, `report`, `patterns`, `reset` |

Bootstrap/init, migrations, replay reset, forced jobs, and deployment are not harmless inspection commands. Review permissions and effects first. Historical holdout flags must not be repeatedly used as a tuning oracle.

### 22.4 Deployment and verification commands

Only with explicit approval and a reviewed clean committed tree:

```powershell
powershell -File deploy\push.ps1 -Server root@<approved-vps-host>
```

On the approved VPS:

```bash
bash /opt/paper-trading/app/deploy/verify_vps.sh
systemctl list-timers 'pt-*'
systemctl is-active pt-api.service pt-feed.service pt-fno-feed.service
journalctl -u pt-job@fno-scan.service --since '15 minutes ago'
```

Read scripts before use. The verification script includes more than passive HTTP checks: it can run dry-run and health work. Its backtest rows are not forward-paper evidence.

### 22.5 Recommended daily review

**Before open:** commit/services, calendar, broker login, resolved instruments, resource headroom, prior unresolved records.

**After open:** fresh quote counts, timestamp ages, actual opening coverage, completed-bar formation, browser WebSocket status.

**During session:** scan cadence, skip reasons, paper trade state transitions, cost geometry, stale/gap behavior, shadow separation.

**After close:** reconcile gross/cost/net, resolve or disclose pending outcomes, inspect learning eligibility/model reasons/recovery decisions, verify backup coverage and alerts.

---

## 23. Source map and handover checklist

### 23.1 Backend source map

| Area | Primary files |
|---|---|
| Entry/config/safety | `src/pt/cli.py`, `config.py`, `safety.py`, `logging_setup.py` |
| Calendar | `src/pt/calendar/trading.py` |
| Data contracts/providers | `src/pt/data/base.py`, `factory.py`, `angel.py`, `yfinance_provider.py` |
| Data normalization/ingestion | `src/pt/data/bars.py`, `daily.py`, `ingest.py`, `validation.py`, `live.py` |
| Core database | `src/pt/db/models.py`, `engine.py`, `bootstrap.py`, `migrate.py` |
| Main migrations | `src/pt/migrations/` |
| Features | `src/pt/features/pivots.py`, `technical.py`, `market_structure.py` |
| Candidates/labels | `src/pt/labeling/setups.py`, `resolve.py` |
| Equity model | `src/pt/model/dataset.py`, `train.py`, `experiment.py`, `production.py`, `registry.py`, `lifecycle.py` |
| Equity strategy | `src/pt/strategy/suggest.py`, `store.py`, `explain.py`, `scalp.py` |
| Equity execution | `src/pt/paper/broker.py`, `pnl.py`, `tick_watcher.py` |
| General costs | `src/pt/costs/base.py`, `config_calculator.py`, `factory.py` |
| Evaluation | `src/pt/evaluation/metrics.py`, `mistakes.py`, `forward.py` |
| Jobs | `src/pt/jobs/daily.py`, `runner.py`, `maintenance.py`, `feed.py`, `replay.py` |
| Alerts | `src/pt/alerts/notify.py` |
| F&O settings/instruments | `src/pt/fno/config.py`, `instruments.py` |
| F&O feed/candles | `src/pt/fno/feed.py`, `book.py`, `tickbars.py` |
| F&O strategy/execution | `src/pt/fno/strategy.py`, `jobs.py`, `watcher.py`, `costs.py` |
| F&O learning/research | `src/pt/fno/learn.py`, `ml.py`, `shadow.py` |
| F&O storage/reporting | `src/pt/fno/models.py`, `queries.py` |
| API/reporting | `src/pt/api/app.py`, `queries.py` |

### 23.2 Frontend and operations map

- `dashboard/src/main.tsx`: routes and query-client integration.
- `dashboard/src/pages/`: individual dashboard pages.
- `dashboard/src/components/`: layout, charts, suggestion cards, live tape/positions, common UI.
- `dashboard/src/lib/`: API client, live connection state, formatting, shared application state.
- `dashboard/dist/`: committed production build served by the backend.
- `deploy/push.ps1`: approved committed-code deployment.
- `deploy/quiesce.sh`: project-only service/job pause procedure.
- `deploy/setup_almalinux.sh`: runtime and service setup.
- `deploy/verify_vps.sh`: deployment checks and smoke paths.
- `deploy/systemd/`: service templates, overrides, schedules.
- `deploy/nginx/`: dashboard reverse proxy configuration.
- `deploy/security/`: prior host-hardening scripts; inspect before applying.
- `scripts/`: dry runs, smoke checks, environment/dependency support utilities.
- `tests/`: regression suite mapped in Section 17.
- `reports/`: historical research reports/metrics, not automatically current performance.
- `AGENTS.md`: engineering rules and historical notes, some explicitly time-stamped or superseded.
- `README.md`: original setup guide; several old status/schedule/security descriptions require interpretation against current source.

### 23.3 Handover checklist for a new collaborator

1. Read Sections 1, 2, 19, and 21 before discussing profitability.
2. Reproduce the local environment without receiving secrets through chat/documents.
3. Run the test/lint/build commands and record skipped tests.
4. Understand the separate equity/futures databases and timestamp conventions.
5. Trace one equity candidate to suggestion, trade, outcome, report, and model.
6. Trace one futures signal through admission, execution, eligibility, and nightly snapshot.
7. Trace a shadow scenario without adding its P&L to executed-paper totals.
8. Review fee-source discrepancies, EV semantics, backup coverage, and recovery gaps.
9. Verify the current deployed marker rather than assuming local HEAD is live.
10. Obtain approval before migrations, production configuration changes, restarts, or deployments.
11. Record experiment/policy changes so incompatible evidence is not pooled.
12. Never represent test success or a small sample of wins as proven real-money readiness.

---

## 24. Glossary and final assessment

| Term | Meaning in this project |
|---|---|
| ATR | Average true range; used for scale-aware stops/targets |
| Pivot | Previous-session-derived price level |
| ORB | Opening-range breakout/breakdown |
| VWAP | Volume-weighted average price; F&O implementation currently uses a tick-count-weighted proxy |
| R:R | Reward distance divided by risk distance |
| EV | Probability-weighted expected value; not equivalent to target-case net |
| Brier score | Mean squared probability error; lower is better |
| ECE | Expected calibration error across probability bins |
| AUC | Ranking discrimination; not a profitability measure |
| Drawdown | Decline from previous equity peak |
| Profit factor | Gross positive net outcomes divided by absolute negative net outcomes, under the stated population |
| Cohort | Evidence population with compatible policy/model/cost/data semantics |
| Walk-forward | Train on earlier data, evaluate on later data repeatedly |
| Calibration | Mapping predictions toward observed event frequencies |
| Incumbent/challenger | Current accepted model versus proposed replacement |
| Shadow | Separate hypothetical observation, not an admitted executed-paper trade |
| Probation | Bounded recovery admission under explicit evidence rules |
| Pending/incomplete | Outcome cannot yet be resolved honestly from available observations |
| Paper-only | Simulated database execution, no broker orders |

### Final assessment

This is a substantial end-to-end engineering and quantitative research foundation: data ingestion, feature construction, strategy decisions, paper execution, cost accounting, audit records, learning gates, shadow observation, dashboarding, and VPS operations are connected rather than existing as isolated notebooks.

Its strongest design principle is not aggressive profit targeting. It is the ability to distinguish a promising idea from insufficient, contaminated, or invalid evidence—and to preserve that distinction through data, execution, learning, and reporting.

The next milestone is to close the documented audit gaps and produce a stable, independently reviewable forward-paper record. Whether that record eventually supports any real-money project remains an open empirical question.

### Documentation verification note

This document was prepared by reviewing the baseline repository configuration, source modules, tests, deployment files, and historical research reports. Historical deployment observations are explicitly attributed to the prior session. No new deployment, real-money enablement, secret disclosure, or trading-logic modification is part of this documentation task. See the task completion message for the documentation-time test rerun result.
