from datetime import UTC, datetime, timedelta

from pt.config import get_settings
from pt.data.factory import get_provider

p = get_provider("angelone")
s = get_settings().symbol("HDFCBANK")
end = datetime.now(UTC)
df = p.get_bars(s, "5m", end - timedelta(days=4), end)
print(df.tail(8).to_string())
print("rows:", len(df))
