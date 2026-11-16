from pt.data.ingest import load_bars

df = load_bars("HDFCBANK", "5m")
print("5m merged:", len(df), df.ts.min(), "->", df.ts.max())
d = load_bars("HDFCBANK", "1d")
print("1d merged:", len(d), d.ts.min().date(), "->", d.ts.max().date())
