# Phase 3 Report: Suggestions, Paper Broker, Outcome Resolution, Mistakes + Accuracy Improvements

Date: 2026-11-06. Raw numbers: `reports/phase3_improvements.json`, `pt replay report`, `pt replay patterns`.

## 1. Summary (plain language)

- The full daily loop now works end to end:
  candidates -> calibrated probability -> expected profit after costs -> abstain-or-suggest -> frozen suggestion
  -> paper trade lifecycle -> costs -> labels for every candidate -> mistake log.
- Accuracy improved through the entry-time feature. The probability of success depends strongly on WHEN
  the entry triggers, and the model now knows this. AUC went from 0.719 to 0.754 and Brier from 0.1490 to
  0.1433, judged on development walk-forward data only.
- Profitability has **not** changed: at p >= 70% and net EV >= Rs 100 the system still almost always says
  "no trade". In a 6-month replay it made 7 suggestions on 6 of 127 days. 6 expired (entry never triggered
  inside the valid window) and 1 filled and won Rs 289. **One trade proves nothing.**

## 2. Accuracy improvements (each tested, kept only if it helped)

Judged on development walk-forward predictions for HDFCBANK + INFY with intraday-resolved labels
(n = 4,311). The final 6 months were NOT used for these decisions.

| Step | What | AUC | Brier | Decision |
|---|---|---|---|---|
| B0 | Phase 2 production (2 stocks) | 0.719 | 0.1490 | baseline |
| B1 | + 9 liquid bank/IT stocks for training (pooled, 6x data) | 0.718 | 0.1483 | accepted (small) |
| B2 | + entry-time feature | **0.754** | **0.1433** | **accepted (large)** |
| B3 | + recency weighting (half-life 1 year) | 0.746 | 0.1443 | rejected |

What the entry-time feature means for you: each suggestion now carries a **valid time window** (for example
"09:20-11:15"). Inside that window the model's probability stays above 70% and the expected net profit stays
above Rs 100. After the window the suggestion expires. The probability shown is the *minimum* within the window.

Training symbols added (used only for learning, never suggested): ICICIBANK, KOTAKBANK, AXISBANK, SBIN,
INDUSINDBK, TCS, WIPRO, HCLTECH, TECHM.

Promoted model: `v20261105-215747-production` (LightGBM + isotonic, 112,589 trades, 2023-11 .. 2026-11).

## 3. What was built

| Part | File |
|---|---|
| Suggestion generator (masked history: only data before D + D's open), entry-time windows, selection (max 1 per stock, 2 per day) | `src/pt/strategy/suggest.py` |
| Plain-language reason + top 3 drivers (TreeSHAP contributions) | `src/pt/strategy/explain.py` |
| Freeze to MySQL (idempotent; DB trigger blocks any edit; live rows can't be deleted) | `src/pt/strategy/store.py` |
| Paper broker: waiting -> entered -> target / stop / time exit, or expired; intraday and final updates; costs | `src/pt/paper/broker.py` |
| Labels for EVERY candidate after the close (future training data) | `label_candidates` in broker |
| Mistake log with context + tags, pattern analysis with confidence intervals | `src/pt/evaluation/mistakes.py` |
| Replay of the whole loop over past days, retraining every 20 trading days on data before each day | `src/pt/jobs/replay.py` |
| New tables: daily_candidates, candidate_outcomes, suggestions, day_decisions, paper_trades, trade_events, mistakes | migration `a0c7dce10dea` |

Each suggestion stores: symbol, date, side, entry and the entry rule, target, stop, R:R, quantity, gross/costs/net
expected profit, net if win / if loss, probability + 95% band + confidence level, reason, top factors,
valid-from/valid-until, model version, frozen time and content hash.

## 4. 6-month replay (2026-05-06 .. 2026-11-05, run_mode = replay)

- 127 trading days, 121 "no trade" days, 7 suggestions, 6 expired, 1 filled (win, +Rs 289 after Rs 83 costs).
- Calibration over all 2,785 triggered candidates (probability at the actual entry time):

| Predicted | n | Actual | 95% CI |
|---|---|---|---|
| 0-10% | 888 | 4.4% | 3-6% |
| 10-20% | 620 | 12.7% | 10-16% |
| 20-30% | 416 | 20.4% | 17-25% |
| 30-40% | 405 | 28.1% | 24-33% |
| 40-50% | 373 | 47.2% | 42-52% |
| 50-60% | 75 | 53.3% | 42-64% |

The model is slightly optimistic in the 20-40% range (by about 5 points), and close elsewhere.

## 5. Where the model fails (mistake patterns, 2,785 triggered candidates)

Statistically clear (95% confidence interval entirely below the 19.4% average win rate):
- **Late entries:** win rate 24% for entries in the 09:xx hour, then 12% at 11h, 3% at 12h, 4% at 13h and
  0% at 14h. Late triggers rarely reach the target before 15:15. The model has learned this (that is the
  entry-time gain), so suggestions now expire early.
- **S1 bounce** (14%) and **classic pivots** (15%) are the weakest. Camarilla is best (35%), but only
  because its targets are close.
- **High-volatility regime** (10-day vol > 1.25x the 60-day vol): 15.7%.
- **INFY** (16.7%) is weaker than HDFCBANK (21.9%), and the model is about 3 points too optimistic on INFY.

Better than average: breakouts above R1 (27.6%), with-gap opens (22.3% and the smallest losses).

## 6. Honest status

- Predictive accuracy is real and improving. Calibrated, AUC 0.75.
- Profitability after costs is still unproven, and very few trades qualify. That is correct behaviour.
- The go-live checklist (Phase 5 dashboard) will need at least 100 resolved paper trades. At the current rate
  that is a long way off. Options to increase quality trades (for you to decide): more traded symbols, Angel One
  minute history (clean labels), index futures.

## 7. Commands

```
pt replay run 2026-05-06 2026-11-05     # full loop over past days (stored as run_mode=replay)
pt replay report                        # results + calibration
pt replay patterns                      # where the model fails
pt replay reset --yes                   # delete replay results (live is protected)
pt model train --promote --reason "..." # new production version
```
