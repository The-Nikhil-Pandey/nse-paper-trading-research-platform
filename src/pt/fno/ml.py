from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta

from sqlalchemy import select

from pt.fno.config import get_fno_settings
from pt.fno.models import FnoModel

SCHEMA = "fno-net-positive-v3-observed-coverage"
MIN_PROBABILITY = 0.60
MAX_AGE_DAYS = 7


def context(cfg) -> dict:
    return {"schema": SCHEMA, "settings": cfg.model_dump(mode="json")}


def context_key(cfg) -> str:
    return json.dumps(context(cfg), sort_keys=True, separators=(",", ":"))


def signal_features(underlying: str, setup: str, side: str, bias: str,
                    entry: float, target: float, stop: float, now: datetime) -> dict:
    risk = abs(entry - stop)
    return {f"underlying={underlying}": 1.0, f"setup={setup}": 1.0,
            f"side={side}": 1.0, f"bias={bias}": 1.0,
            f"hour={now.hour}": 1.0, "stop_pct": risk / entry,
            "rr": abs(target - entry) / risk}


def probability(artifact: dict, features: dict) -> float:
    score = artifact["intercept"] + sum(artifact["weights"].get(k, 0.0) * v for k, v in features.items())
    logit = artifact["calibration_slope"] * score + artifact["calibration_intercept"]
    return 1 / (1 + math.exp(-max(-700, min(700, logit))))


def active_model(session, day: date, cfg) -> FnoModel | None:
    rows = session.scalars(select(FnoModel).where(
        FnoModel.status == "promoted", FnoModel.asof < day,
        FnoModel.asof >= day - timedelta(days=MAX_AGE_DAYS),
        FnoModel.trained_through < day,
        FnoModel.created_at < datetime.combine(day, datetime.min.time()),
    ).order_by(FnoModel.id.desc())).all()
    return next((r for r in rows if r.artifact.get("context") == context(cfg)), None)


def validate_model(rows: list[dict], cfg, incumbent: FnoModel | None = None) -> dict:
    rows = sorted(rows, key=lambda r: (r["day"], r["id"]))
    days = sorted({r["day"] for r in rows})
    result = {"status": "not_ready", "reason": "insufficient_sessions", "samples": len(rows),
              "sessions": len(days), "required_sessions": 35, "artifact": {}, "trained_through": None}
    if len(days) < 35:
        return result
    valid_start, calibration_start = days[-10], days[-15]
    train = [r for r in rows if r["day"] < calibration_start]
    calibration = [r for r in rows if calibration_start <= r["day"] < valid_start]
    validation = [r for r in rows if r["day"] >= valid_start]
    blocks = [train, calibration, validation]
    result["splits"] = [{"from": str(b[0]["day"]), "to": str(b[-1]["day"]), "n": len(b)} for b in blocks]
    if any(len(b) < minimum for b, minimum in zip(blocks, (100, 30, 50), strict=True)):
        result["reason"] = "insufficient_split_samples"
        return result
    if any(min(sum(r["net"] > 0 for r in b), sum(r["net"] <= 0 for r in b)) < 10 for b in blocks):
        result["reason"] = "insufficient_class_samples"
        return result
    import numpy as np
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression

    vectorizer = DictVectorizer()
    x = vectorizer.fit_transform([r["features"] for r in train])
    classifier = LogisticRegression(C=0.5, max_iter=500, random_state=17)
    classifier.fit(x, [int(r["net"] > 0) for r in train])
    scores = classifier.decision_function(vectorizer.transform([r["features"] for r in calibration]))
    calibrator = LogisticRegression(C=1.0, random_state=17)
    calibrator.fit(scores.reshape(-1, 1), [int(r["net"] > 0) for r in calibration])
    artifact = {"context": context(cfg), "weights": dict(zip(vectorizer.get_feature_names_out(),
                classifier.coef_[0].tolist(), strict=True)), "intercept": float(classifier.intercept_[0]),
                "calibration_slope": float(calibrator.coef_[0, 0]),
                "calibration_intercept": float(calibrator.intercept_[0]),
                "threshold": MIN_PROBABILITY, "label": "net_positive_after_configured_costs"}
    p = np.array([probability(artifact, r["features"]) for r in validation])
    y = np.array([r["net"] > 0 for r in validation], dtype=float)
    prior = float(np.mean([r["net"] > 0 for r in train]))
    brier = float(np.mean((p - y) ** 2))
    baseline_brier = float(np.mean((prior - y) ** 2))
    ece = 0.0
    for lower in np.arange(0.0, 1.0, 0.1):
        mask = (p >= lower) & (p < lower + 0.1 + (1e-12 if lower > 0.89 else 0))
        if mask.any():
            ece += float(mask.mean() * abs(p[mask].mean() - y[mask].mean()))
    selected = [r for r, pred in zip(validation, p, strict=True) if pred >= MIN_PROBABILITY]
    daily = np.array([sum(r["net"] for r in selected if r["day"] == d) for d in days[-10:]])
    rng = np.random.default_rng(17)
    lower_net = float(np.quantile(rng.choice(daily, size=(2000, len(daily))).mean(axis=1), 0.025))
    result.update(artifact=artifact, trained_through=calibration[-1]["day"],
                  brier=brier, baseline_brier=baseline_brier, calibration_error=ece,
                  selected_samples=len(selected), selected_sessions=len({r["day"] for r in selected}),
                  selected_net=float(daily.sum()), daily_net_ci_lower=lower_net,
                  validation_all_net=float(sum(r["net"] for r in validation)),
                  validation_start=str(valid_start), validation_end=str(days[-1]),
                  evidence="Chronological held-out paper outcomes; not executable-profit proof; no final refit.")
    if incumbent is not None:
        if (incumbent.trained_through is None or incumbent.trained_through >= valid_start
                or incumbent.created_at.date() >= valid_start):
            result["reason"] = "insufficient_common_incumbent_window"
            return result
        old_p = np.array([probability(incumbent.artifact, r["features"]) for r in validation])
        old_brier = float(np.mean((old_p - y) ** 2))
        old_net = float(sum(r["net"] for r, pred in zip(validation, old_p, strict=True)
                            if pred >= incumbent.artifact["threshold"]))
        result.update(incumbent_brier=old_brier, incumbent_net=old_net)
        if brier > old_brier or daily.sum() < old_net:
            result.update(status="rejected", reason="incumbent_not_improved")
            return result
    passed = (brier < baseline_brier and ece <= 0.1 and len(selected) >= 30
              and len({r["day"] for r in selected}) >= 5 and lower_net > 0
              and daily.sum() >= sum(r["net"] for r in validation)
              and artifact["calibration_slope"] > 0)
    result.update(status="promoted" if passed else "rejected",
                  reason="validation_passed" if passed else "validation_gates_failed")
    return result


def training_rows(session, day: date, eligibility, cfg) -> list[dict]:
    from pt.fno.models import FnoOutcome, FnoSignal, FnoTrade

    pending_days = select(FnoTrade.trade_date).where(FnoTrade.status.in_(["waiting", "entered"]))
    records = session.execute(select(FnoOutcome, FnoSignal).join(
        FnoSignal, FnoSignal.id == FnoOutcome.signal_id).where(
        eligibility, FnoOutcome.trade_date <= day, FnoOutcome.trade_date >= day - timedelta(days=365),
        FnoOutcome.resolved_at < datetime.combine(day + timedelta(days=1), datetime.min.time()),
        FnoOutcome.trade_date.not_in(pending_days),
    ).order_by(FnoOutcome.id)).all()
    out, seen = [], set()
    for outcome, signal in records:
        snapshot = (signal.features or {}).get("learning", {})
        features = snapshot.get("features", {})
        if (outcome.trade_id in seen or snapshot.get("context") != context(cfg) or not features
                or not math.isfinite(outcome.net) or signal.frozen_at.date() != outcome.trade_date
                or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in features.values())):
            continue
        seen.add(outcome.trade_id)
        out.append({"id": outcome.id, "day": outcome.trade_date,
                    "net": float(outcome.net), "features": features})
    return out


def train_nightly(session, day: date, now: datetime, eligibility, stats: dict | None = None) -> dict:
    cfg = get_fno_settings()
    if day >= now.date():
        from pt.calendar.trading import get_calendar
        if day > now.date() or now < get_calendar().session_close(day):
            return {"status": "not_ready", "reason": "session_not_closed"}
    previous = session.scalars(select(FnoModel).where(
        FnoModel.status == "promoted", FnoModel.asof <= day,
        FnoModel.created_at <= now.replace(tzinfo=None),
    ).order_by(FnoModel.id.desc()).with_for_update()).all()
    incumbent = next((r for r in previous if r.artifact.get("context") == context(cfg)), None)
    rows = training_rows(session, day, eligibility, cfg)
    result = validate_model(rows, cfg, incumbent)
    if rows and max(r["day"] for r in rows) != day:
        result.update(status="not_ready", reason="latest_validation_session_missing")
    result["population"] = "Eligible executed paper trades with matching frozen features; selection bias remains."
    metrics = {k: v for k, v in result.items() if k not in ("artifact", "trained_through")}
    stored_metrics = {**metrics, "context_key": context_key(cfg),
                      "setup_stats": [{"underlying": u, "setup": st, **v} for (u, st), v in (stats or {}).items()]}
    record = FnoModel(asof=day, trained_through=result["trained_through"], status=result["status"],
                      artifact=result["artifact"], metrics=stored_metrics, created_at=now.replace(tzinfo=None))
    session.add(record)
    session.flush()
    return {"id": record.id, **metrics}
