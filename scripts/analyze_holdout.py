"""Diagnose why few trades pass the EV filter (development helper; uses dev walk-forward only for decisions)."""
import pandas as pd

from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.model.experiment import INTRADAY
from pt.model.train import feature_columns, prepare, walk_forward

pd.set_option("display.width", 220)
ds = pd.read_pickle("artifacts/dataset.pkl")
cfg = get_settings()
d = prepare(ds, get_cost_calculator(), cfg.strategy)
dev = d[d.trade_date < pd.Timestamp("2026-05-06").date()]
dev = dev[dev.resolution.isin(INTRADAY)]
feats = feature_columns(d, True)
pred, _ = walk_forward(dev, feats, pd.Timestamp("2025-08-07").date(), pd.Timestamp("2026-05-06").date())
pred["pbin"] = pd.cut(pred.p, [0, .3, .4, .5, .6, .7, .8, 1.0])
print("DEV walk-forward: realized outcome by predicted probability")
print(pred.groupby("pbin", observed=True).agg(n=("win", "size"), win=("win", "mean"), net=("net", "mean"),
      net_win=("net_win", "mean"), net_loss=("net_loss", "mean"), ev=("ev_net", "mean"),
      time_share=("exit_reason", lambda s: (s == "time").mean()), rr=("rr", "mean")).round(2))
print("\ntime-exit realized net by side of p:")
print(pred[pred.exit_reason == "time"].groupby("pbin", observed=True)["net"].agg(["size", "mean"]).round(1))
print("\ncost per round trip (mean):", round(pred.costs.mean(), 1), " gross per trade (mean):",
      round(pred.gross.mean(), 1))
print("\nnet_win distribution:", pred.net_win.describe().round(0).to_dict())
print("\nby setup in p>=0.6:")
print(pred[pred.p >= .6].groupby(["pivot_method", "setup"]).agg(n=("win", "size"), win=("win", "mean"),
      net=("net", "mean"), rr=("rr", "mean")).round(2))
