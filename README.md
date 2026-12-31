# NSE Paper Trading Research Platform

A research-oriented platform for Indian equity and futures markets, designed to study financial signals, evaluate model-generated predictions, simulate trade execution, and measure outcomes under transaction-cost assumptions.

**Project Owner:** Nikhil Pandey
**Project Type:** Financial Research / Paper Trading / Machine Learning
**Execution Mode:** Simulation Only

> **Important:** This is a paper-trading research platform. It does not execute real orders and does not establish a profitable trading strategy or guarantee investment returns.

## Overview

The platform provides an automated research environment for observing Indian markets, generating rule-based and model-scored trade ideas, simulating their execution, evaluating outcomes, and using eligible historical observations to inform subsequent research.

It contains two deliberately separated research engines:

### 1. Equity Research Engine
- Configured universe of NSE stocks.
- Daily pivot and VWAP-level candidate generation.
- Calibrated probability-model evaluation.
- Intraday heuristic scalp setups.
- Simulated entry and exit monitoring.
- Transaction-cost-aware outcome analysis.

### 2. Futures Research Engine
- Index and stock futures instrument resolution.
- Opening-range and VWAP-proxy signals.
- Market breadth and regime evaluation.
- Cost-aware admission gates.
- Learned gates and optional validated probability models.
- Separate paper execution and research storage.

## Key Capabilities

- Historical daily and intraday market-data acquisition.
- Corporate-action-aware price handling.
- Live market-data integration through Angel One.
- Historical data fallback through yfinance.
- Tick-based quote and chart processing.
- Simulated paper trade lifecycle.
- Gross, transaction-cost and net outcome accounting.
- Model training, calibration and evaluation.
- Shadow research and separate scenario tracking.
- Authenticated monitoring dashboard.
- Automated jobs, health checks and operational monitoring.
- Database backup and deployment tooling.

## Architecture

```
                 Historical Market Data
                          |
              Data Validation & Normalization
                          |
                Versioned Price Storage
                          |
                  Feature Engineering
                          |
             +------------+------------+
             |                         |
        Equity Engine             Futures Engine
             |                         |
       Candidate Generation       Signal Generation
             |                         |
       Model Evaluation           Admission Gates
             |                         |
       Frozen Suggestions         Shadow Research
             |                         |
       Paper Execution            Paper Execution
             |                         |
       Outcome Evaluation         Outcome Evaluation
             |                         |
       Learning & Reporting       Learning & Reporting
             +------------+------------+
                          |
                   FastAPI Backend
                          |
                   React Dashboard
```

The equity and futures engines maintain separate research databases and accounting paths.

## Technology Stack

| Layer | Technologies |
|---|---|
| Backend | Python, FastAPI, Uvicorn |
| CLI | Typer |
| Frontend | React, TypeScript, Vite |
| UI | Tailwind CSS |
| Database | MariaDB / MySQL |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Data Processing | pandas, NumPy |
| Machine Learning | scikit-learn, LightGBM |
| Statistical Analysis | SciPy |
| Data Providers | Angel One SmartAPI, yfinance |
| Charts | Lightweight Charts, Recharts |
| Scheduling | systemd timers |
| Reverse Proxy | Nginx |
| Testing | pytest |
| Linting | Ruff |

## Research and Evaluation

The platform is designed to investigate questions such as:

- Can a defined setup predict a useful intraday move better than an appropriate baseline?
- Does predictive information survive transaction costs and conservative execution assumptions?
- Are results consistent across independent sessions and market regimes?
- Can the system identify insufficient evidence and abstain from admitting a setup?
- Can decisions be reconstructed from frozen inputs and model-version metadata?

The evaluation framework distinguishes between predictive performance, paper execution outcomes and economic profitability.

## Research Integrity and Safety

The following principles are central to the project:

- Paper-only execution.
- No real-order submission implementation.
- No future outcome leakage into earlier decisions.
- Separation of shadow, replay and executed-paper results.
- Explicit transaction-cost accounting.
- Preservation of historical records and exclusion of ineligible evidence.
- Chronological model development and validation.
- No unsupported claims of profitability.

## Verification

The documented implementation baseline recorded:

- 321 tests passed.
- 5 tests skipped.
- 68 focused F&O tests passed.
- Ruff checks clean.
- Frontend production build successful.

These are historical software-verification results, not a guarantee of current test status or evidence of trading profitability.

To reproduce verification, use the current project environment:

```powershell
python -m pytest tests
python -m ruff check src tests scripts
```

From the `dashboard/` directory:

```powershell
npm run build
```

Optional database and network integration tests require their intended environments and should be run separately.

## Known Limitations

This is an active research and engineering project. Known limitations include:

- Limited and changing research cohorts.
- Potential selection bias in executed-paper model observations.
- Multiple-strategy comparison and overfitting risks.
- Unvalidated spread, queue, partial-fill and market-impact assumptions.
- Incomplete cross-engine portfolio-risk validation.
- Operational, database and backup issues requiring further audit.
- No established evidence of real-money profitability.

These limitations are part of the research status, not claims of completed fixes.

## Project Scope

The platform is intended for software engineering, financial-data research, experimental evaluation and simulated execution.

It is not:

- An investment advisory service.
- A guaranteed-profit trading bot.
- A live-order execution system.
- A validated automated investment strategy.

## Future Research Directions

- Stronger forward-evidence collection.
- More robust temporal and leakage controls.
- Improved execution realism.
- Better statistical validation across market regimes.
- Improved model calibration and abstention.
- Stronger operational reliability and reproducibility.

## Responsible Use

Use the platform in a controlled research environment. Review data permissions, broker terms, applicable regulations and security configuration before enabling integrations.

Never publish credentials, API tokens, account identifiers, private market data or production secrets.

## Author

**Nikhil Pandey**

Software Engineer | Financial Research Systems | Python | React | Machine Learning

This repository documents an ongoing engineering and research project. Implementation details, test results and limitations should be interpreted against the specific commit being reviewed.

---

For detailed setup, operations and deployment instructions, see `docs/SETUP_AND_OPERATIONS.md`.

For the full research-style technical overview (architecture, strategies, learning methodology, security, audit register and roadmap), see `PROJECT_RESEARCH_AND_TECHNICAL_OVERVIEW.md`.
