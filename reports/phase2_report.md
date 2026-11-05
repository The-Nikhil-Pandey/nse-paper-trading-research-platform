# Phase 2 Report: Pivots, Features, Costs, Model, Validation

Date: 2026-11-06. Data up to 2026-11-05. Raw numbers: `reports/phase2_metrics.json`.

## 1. Summary (plain language)

- The model has **real predictive skill**. On the 6 months it had never seen it ranks trades well
  (AUC 0.73), and its probabilities are honest: when it says "30-40%", about 29% win; when it says "40-50%", 40% win.
- **But no pivot setup makes money after costs on these two stocks at a 70% probability bar.** In the unseen
  6 months the model never reached 70% on any trade worth Rs 100 net, so the system would have said
  "no trade today" every day. The same thing happened in the development walk-forward: almost no qualifying
  trades, and the few that qualified were coin flips.
- Taking every pivot trade blindly would have lost **Rs 4.87 lakh** over those 6 months (2,785 trades), and
  Rs 2.30 lakh of that was costs alone. One trade per stock per day: -Rs 43,365 on 220 trades.
- So right now the system correctly protects your money by **abstaining**. That is the designed behaviour.
  It does not prove the idea is profitable.

The 80-90% accuracy target is not reachable honestly with this data. I did not tune the model toward it,
because that produces a model that only looks good on the past.

## 2. What was built

| Part | File |
|---|---|
| Clean daily series (drops holidays/Muhurat/placeholder bars, rebuilds a missing day from 5m/60m) | `src/pt/data/daily.py` |
| Pivots: classic, Fibonacci, Camarilla, always from the previous session | `src/pt/features/pivots.py` |
| Features: returns 1/3/5/10d, ATR, volatility, volume change, SMA distance/slope, RSI, weekday, distance from every pivot level, gap and open position (open features), NIFTY / BANKNIFTY / India VIX context | `src/pt/features/technical.py` |
| Candidate setups: S1/S2 bounce, R1/R2 rejection, R1 breakout, S1 breakdown, each with 2 targets x 2 stop sizes fixed in advance | `config/settings.yaml`, `src/pt/labeling/setups.py` |
| Outcome resolution (5m -> 60m -> daily; conservative ambiguity rules) | `src/pt/labeling/resolve.py` |
| Costs: `CostCalculator` interface + config implementation, hand-calculated tests | `src/pt/costs/` |
| Paper P&L with slippage and expected-value math | `src/pt/paper/pnl.py` |
| LightGBM + time-ordered isotonic calibration + walk-forward | `src/pt/model/train.py` |
| Experiment (variant selection on walk-forward, one-time holdout) | `src/pt/model/experiment.py` |
| Model versions stored in MySQL (`model_versions`, artifact + checksum) | `src/pt/model/registry.py` |

Commands: `pt model experiment [--holdout]`, `pt model train [--promote]`.

## 3. Data and label quality (the biggest limitation)

| Resolution used to decide "target or stop first" | Triggered trades | Ambiguous |
|---|---|---|
| 5-minute (last 60 days) | 976 | 0.2% |
| 60-minute (last ~2 years) | 10,747 | 14.9% |
| Daily only (older history) | 24,111 | 37.7% |

With only a daily candle, a target and a stop in the same day cannot be ordered, so it counts as a loss (your
rule). That makes older labels pessimistic. Trades are therefore **judged only on 5m/60m labels**. yfinance
gives no older intraday data for free. **Angel One historical minute candles (Phase 6) will fix this** and
are the single biggest expected improvement.

## 4. Method

- Candidates: 102,426 over 2021-02-08 .. 2026-11-05; 35,834 triggered.
  Every candidate is labeled, not only suggested ones, to avoid selection bias.
- Entries only from 09:20 (after the open is known) until 14:30; forced exit at 15:15 (intraday segment).
- Slippage 3 bps on stop entries, stop exits and time exits. All costs per `config/costs.yaml`.
- Final test: **2026-05-06 .. 2026-11-05 (6 months)**, never used for any design choice.
- Development walk-forward: 3 folds of 3 months (2025-08 .. 2026-05). Each fold uses only data before it.
- Variant chosen by Brier score (a proper accuracy measure for probabilities), not by profit:
  A) intraday labels only, B) all labels with rolling 3 years, C) without open features.
  B was selected (Brier 0.1490 vs 0.1511 / 0.1513).

**Honesty note on the holdout:** I looked at the holdout once with the first version (target/stop geometry
and no market context). The model was well calibrated then too, but every high-probability trade had a tiny
target (R:R 0.13-0.20). Those wins were Rs 50-70 and the losses Rs 1,000+, so a 70% win rate still lost money.
I then changed the setup design (min R:R 0.5, a 2x2 grid of targets/stops, market context). **That change was
justified with development data only**, but the holdout can no longer be called perfectly untouched. The truly
clean test is the forward paper trading from Phase 3/4 onward.

## 5. Results

### Development walk-forward (out-of-sample, 5m/60m labels, n = 4,311)
AUC 0.719, Brier 0.1490 vs 0.1638 for "always predict the average". Trading at p >= 0.70 and EV >= Rs 100:
3 trades, 1 win, average -Rs 596. Not usable.

### Final 6-month test (n = 2,785 triggered candidates)
| Metric | Value |
|---|---|
| Base win rate (target before stop) | 19.4% |
| AUC | 0.732 |
| Brier (lower is better) | 0.1412 vs 0.1561 baseline |
| Trades at p >= 0.70 and EV >= Rs 100 | **0** |
| Trades at p >= 0.50 and EV >= Rs 100 | 3 (1 win, total -Rs 16) |
| Take every trigger (no model) | 2,785 trades, win 19.4%, avg -Rs 175, PF 0.58, costs Rs 2.30 lakh |
| One trade per stock per day (no model) | 220 trades, win 18.2%, avg -Rs 197, PF 0.53 |

Accuracy / precision / recall at a 0.5 cut-off, with confidence intervals, are in the JSON. Because almost
nothing is above 0.5, accuracy there just equals "predict loss". That is why I report AUC, Brier and calibration.

### Calibration on the final 6 months
| Predicted | Trades | Actual win rate |
|---|---|---|
| 0-10% | 666 | 5.7% |
| 10-20% | 640 | 10.3% |
| 20-30% | 564 | 19.1% |
| 30-40% | 361 | 28.8% |
| 40-50% | 538 | 40.0% |
| 50-60% | 16 | 50.0% |

The model slightly over-estimates (by 3-5 points). The live system will track this daily.

### Setups and pivot methods (final 6 months, no model)
All six setup families lost money after costs (average -Rs 118 to -Rs 229 per trade). Breakouts lost least.
Camarilla had the highest win rate (35.5%, avg -Rs 101), then Fibonacci (20.7%), then Classic (15.4%).
Higher win rate here comes from closer targets, not from an edge.

Most important features: reward size in ATR, distance of the open from the entry, R:R, NIFTY trend
(distance from 20-day average), India VIX 5-day change, NIFTY/BANKNIFTY 5-day returns.

## 6. Production model

`v20261105-211520-B_all_open` is promoted: LightGBM + isotonic calibration, trained on 2023-11-06 .. 2026-11-05
(18,208 trades) after the one-time holdout check, as the plan requires. It is stored in MySQL with a SHA-256 checksum.

## 7. Recommendations (please decide)

1. **Keep the strict rules (70% and Rs 100).** The system will mostly say "no trade". That is honest.
   Lowering the bar to get trades would have lost money in every test.
2. **Phase 6 Angel One minute history is the most valuable next step**: clean labels for 5+ years instead of
   2 years of 60m data.
3. Possible strategy improvements, to be tested only on new data to avoid overfitting: trading the index
   futures instead of two stocks (lower relative cost), adding more liquid stocks (more trades to learn from),
   and swing/positional pivots (fewer cost-heavy round trips). I have not tried these.
4. Continue to Phase 3/4 anyway. Forward paper trading is the only fully clean test, and the loop records
   every candidate so the model keeps learning.
