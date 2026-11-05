"""Ad-hoc data-quality exploration of stored bars (read-only)."""
import sys

from pt.calendar.trading import IST
from pt.data.ingest import load_bars

sym = sys.argv[1] if len(sys.argv) > 1 else "HDFCBANK"
for iv in ("5m", "60m"):
    df = load_bars(sym, iv)
    t = df["ts"].dt.tz_convert(IST)
    df["d"], df["hm"] = t.dt.date, t.dt.strftime("%H:%M")
    print(f"--- {sym} {iv}: bars per day distribution")
    print(df.groupby("d").size().value_counts().to_string())
    print("zero-volume bar times:", df[df.volume == 0]["hm"].value_counts().head(5).to_dict())
    allhm = sorted(df["hm"].unique())
    cnt = df.groupby("hm").size()
    print("times present on fewer days than max:", cnt[cnt < cnt.max()].to_dict())
d1 = load_bars(sym, "1d")
d1["d"] = d1["ts"].dt.tz_convert(IST).dt.date
print("--- 1d last 5:\n", d1.tail(5)[["d", "open", "high", "low", "close", "adj_close", "volume"]].to_string())
print("1d first:", d1["d"].min(), "count", len(d1))

from sqlalchemy import text  # noqa: E402

from pt.db.engine import session_scope  # noqa: E402

with session_scope() as s:
    print("missing sessions:", s.execute(text(
        "SELECT `interval`, JSON_VALUE(details,'$.date') FROM data_quality_issues "
        "WHERE check_name='missing_session' AND symbol=:s"), {"s": sym}).all())
