"""Market-structure / price-action features on the DAILY series (computed per session,
then shifted by build_features -> pre-open safe).

Covers (approximations on daily candles, honest proxies):
- EMA20/EMA50 distance & slope, EMA cross state        (image: Moving Averages)
- liquidity_20: log average daily turnover           (image: Liquidity)
- structure_score: HH/HL (+1) vs LH/LL (-1)          (image: Market Structure HH HL LH LL)
- bos_up_5 / bos_dn_5: Break of Structure within 5d  (image: BOS)
- choch_5: change of character within 5d             (image: ChoCH)
- fvg_up_atr / fvg_dn_atr: size of the nearest unfilled Fair Value Gap in ATR (image: FVG)
- ob_dist_atr: distance to the nearest prior order block midpoint (image: Order Blocks, SMC proxy)
- brk_level / open_dist_brk: last breakout level; its distance to today's open (Breakout & Retest)
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def _swings(df: pd.DataFrame, w: int = 2) -> tuple[pd.Series, pd.Series]:
    """Rolling swing high/low values (w bars each side, confirmed)."""
    h, l = df["high"], df["low"]  # noqa: E741
    sh = h[(h == h.rolling(2 * w + 1, center=True).max())]
    sl = l[(l == l.rolling(2 * w + 1, center=True).min())]
    return sh, sl


def _last_two(s: pd.Series, index, w: int) -> tuple[pd.Series, pd.Series]:
    """(latest CONFIRMED swing value, previous confirmed swing value) as of each date.
    A swing at position p is only known after w more bars (center=True needs w future bars),
    so it becomes usable at p + w — using it earlier would leak the future."""
    occ = s.dropna()
    if occ.empty:
        nan = pd.Series(np.nan, index=index)
        return nan, nan.copy()
    pos = np.array([index.get_loc(i) for i in occ.index])
    conf = pd.Series(occ.values, index=index[np.minimum(pos + w, len(index) - 1)])
    conf = conf.groupby(level=0).last()
    last = conf.reindex(index).ffill()
    prev = pd.Series(conf.shift(1).values, index=conf.index).reindex(index).ffill()
    return last, prev


def structure_features(daily: pd.DataFrame, atr: pd.Series) -> pd.DataFrame:
    c, h, l = daily["close"], daily["high"], daily["low"]  # noqa: E741
    n = len(daily)
    ema20, ema50 = _ema(c, 20), _ema(c, 50)
    turnover = (c * daily["volume"]).replace(0, np.nan)

    sh, sl = _swings(daily)
    sh1, sh2 = _last_two(sh, daily.index, 2)
    sl1, sl2 = _last_two(sl, daily.index, 2)
    hh = (sh1 > sh2).astype(float)
    hl = (sl1 > sl2).astype(float)
    lh = (sh1 < sh2).astype(float)
    ll = (sl1 < sl2).astype(float)
    structure = (hh + hl - lh - ll).clip(-1, 1)

    # BOS: close crosses the most recent swing high/low
    bos_up = ((c > sh1) & (c.shift(1) <= sh1)).rolling(5, min_periods=1).max()
    bos_dn = ((c < sl1) & (c.shift(1) >= sl1)).rolling(5, min_periods=1).max()

    # ChoCH: BOS in the opposite direction of the prevailing structure (first within 5d)
    prev_trend = structure.shift(6)
    choch = (((bos_up.astype(bool)) & (prev_trend < 0)) | ((bos_dn.astype(bool)) & (prev_trend > 0))
             ).rolling(5, min_periods=1).max()

    # Fair value gaps: bullish FVG when low[i] > high[i-2]; bearish when high[i] < low[i-2]
    gap_mid_up, gap_bot_up = (l.shift(0) + h.shift(2)) / 2, h.shift(2)
    is_fvg_up = (l > h.shift(2))
    gap_mid_dn, gap_top_dn = (h.shift(0) + l.shift(2)) / 2, l.shift(2)
    is_fvg_dn = (h < l.shift(2))
    fvg_up = np.full(n, np.nan)
    fvg_dn = np.full(n, np.nan)
    gm_u, gb_u = gap_mid_up.values, gap_bot_up.values
    gm_d, gt_d = gap_mid_dn.values, gap_top_dn.values
    fu, fd = is_fvg_up.values, is_fvg_dn.values
    closes = c.values
    for i in range(n):
        for j in range(max(0, i - 14), i + 1):          # nearest unfilled gap within ~15 sessions
            if fu[j] and closes[i] > gb_u[j]:            # still unfilled if price hasn't re-entered
                fvg_up[i] = gm_u[j]
        for j in range(max(0, i - 14), i + 1):
            if fd[j] and closes[i] < gt_d[j]:
                fvg_dn[i] = gm_d[j]
    fvg_up_atr = pd.Series(np.where(np.isnan(fvg_up), 0, (fvg_up - c) / atr), index=daily.index)
    fvg_dn_atr = pd.Series(np.where(np.isnan(fvg_dn), 0, (c - fvg_dn) / atr), index=daily.index)

    # Order block proxy: midpoint of the most recent strong counter candle before a >1 ATR move
    big_up = (c - daily["open"] > 0.8 * atr) & ((h - l) > atr)
    big_dn = (daily["open"] - c > 0.8 * atr) & ((h - l) > atr)
    ob_up_mid = ((daily["open"] + daily["low"]) / 2).where(big_dn).ffill().where(
        pd.Series(range(n), index=daily.index) -
        pd.Series(np.where(big_dn, range(n), np.nan), index=daily.index).ffill() <= 15)
    ob_dn_mid = ((daily["open"] + daily["high"]) / 2).where(big_up).ffill().where(
        pd.Series(range(n), index=daily.index) -
        pd.Series(np.where(big_up, range(n), np.nan), index=daily.index).ffill() <= 15)
    ob_dist_atr = np.where(ob_up_mid.notna() & (c > ob_up_mid), (c - ob_up_mid) / atr,
                           np.where(ob_dn_mid.notna() & (c < ob_dn_mid), (ob_dn_mid - c) / atr, 0.0))

    # Last breakout level (highest high of previous 20d that D-1 close exceeded)
    prior_high = h.shift(1).rolling(20).max()
    brk_level = prior_high.where(c > prior_high).ffill()

    return pd.DataFrame({
        "ema20_dist": c / ema20 - 1, "ema50_dist": c / ema50 - 1,
        "ema20_slope5": ema20.pct_change(5, fill_method=None),
        "ema_cross": (ema20 > ema50).astype(float) - (ema20 < ema50).astype(float),
        "liquidity_20": np.log(turnover.rolling(20).mean()),
        "structure_score": structure,
        "bos_up_5": bos_up.fillna(0), "bos_dn_5": bos_dn.fillna(0), "choch_5": choch.fillna(0),
        "fvg_up_atr": fvg_up_atr.clip(-3, 3), "fvg_dn_atr": fvg_dn_atr.clip(-3, 3),
        "ob_dist_atr": pd.Series(ob_dist_atr, index=daily.index).clip(-3, 3),
        "brk_level": brk_level,
    }, index=daily.index)


def _vwap(b: pd.DataFrame) -> float | None:
    tp = (b["high"] + b["low"] + b["close"]) / 3
    v = b["volume"].clip(lower=0)
    return float((tp * v).sum() / v.sum()) if v.sum() > 0 else None


def prev_vwap_map(by_day: dict) -> dict:
    """{day: VWAP of the previous available session} from grouped intraday bars."""
    days = sorted(by_day)
    out = {}
    for i in range(1, len(days)):
        v = _vwap(by_day[days[i - 1]])
        if v is not None:
            out[days[i]] = v
    return out


STRUCTURE_COLS = ["ema20_dist", "ema50_dist", "ema20_slope5", "ema_cross", "liquidity_20",
                  "structure_score", "bos_up_5", "bos_dn_5", "choch_5", "fvg_up_atr", "fvg_dn_atr",
                  "ob_dist_atr"]
