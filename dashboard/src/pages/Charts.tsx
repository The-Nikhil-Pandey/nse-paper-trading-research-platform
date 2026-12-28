import type { SeriesMarker, Time } from "lightweight-charts";
import { CandlestickChart } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import CandleChart, { type PriceLine } from "../components/CandleChart";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, Segmented } from "../components/ui";
import { useApi } from "../lib/api";
import { useLiveQuotes } from "../lib/live";
import { dateFmt, px, setupName, STATUS } from "../lib/format";

/** Live tick sparkline for one symbol — accumulates LTPs from /ws/quotes. */
function LiveSpark({ symbol }: { symbol: string }) {
  const { quotes, connected } = useLiveQuotes();
  const ticks = useRef<number[]>([]);
  const [, force] = useState(0);
  const ltp = quotes[symbol]?.price;

  useEffect(() => { ticks.current = []; }, [symbol]);
  useEffect(() => {
    if (ltp && ticks.current[ticks.current.length - 1] !== ltp) {
      ticks.current = [...ticks.current.slice(-119), ltp];
      force((n) => n + 1);
    }
  }, [ltp]);

  if (!connected || !ltp) return null;
  const t = ticks.current;
  const lo = Math.min(...t), hi = Math.max(...t), span = hi - lo || 1;
  const pts = t.map((v, i) => `${(i / Math.max(t.length - 1, 1)) * 100},${30 - ((v - lo) / span) * 26}`).join(" ");
  const up = t.length > 1 && t[t.length - 1] >= t[0];
  return (
    <span className="flex items-center gap-2">
      <span className={`num text-sm font-semibold ${up ? "text-emerald-500" : "text-rose-500"}`}>{px(ltp)}</span>
      {t.length > 1 && (
        <svg viewBox="0 0 100 32" className="h-6 w-16" preserveAspectRatio="none">
          <polyline fill="none" stroke={up ? "#10b981" : "#f43f5e"} strokeWidth="1.5" points={pts} />
        </svg>
      )}
      <span className="text-[10px] uppercase tracking-wide text-emerald-500">live</span>
    </span>
  );
}

const LEVEL_COLOR: Record<string, string> = {
  R3: "#f43f5e", R2: "#fb7185", R1: "#fda4af", P: "#a78bfa", S1: "#6ee7b7", S2: "#34d399", S3: "#10b981",
};

const istEpoch = (iso?: string | null) => {
  if (!iso) return null;
  const d = new Date(iso);
  return Math.floor((d.getTime() + 5.5 * 3600 * 1000) / 1000);   // chart axis uses IST wall-clock
};

export default function Charts() {
  const me = useApi<any>("/api/auth/me", { modeAware: false });
  const symbols: string[] = me.data?.symbols ?? ["HDFCBANK", "INFY"];
  const [sym, setSym] = useState("HDFCBANK");
  const [day, setDay] = useState("");
  const [method, setMethod] = useState("classic");
  const trades = useApi<any[]>("/api/trades");
  const q = useApi<any>(`/api/chart/${sym}${day ? `?day=${day}` : ""}`);
  const d = q.data;

  const piv = d?.pivots?.[method] ?? {};
  const pivotLines: PriceLine[] = useMemo(() => Object.entries(piv).map(([k, v]) => ({
    price: v as number, color: LEVEL_COLOR[k], title: k, dashed: k !== "P",
  })), [piv]);

  const tradeLines: PriceLine[] = useMemo(() => (d?.trades ?? []).flatMap((t: any) => [
    { price: t.entry, color: "#22d3ee", title: `Entry ${t.side}`, width: 2 as const },
    { price: t.target, color: "#10b981", title: "Target", width: 2 as const },
    { price: t.stop, color: "#f43f5e", title: "Stop", width: 2 as const },
  ]), [d]);

  const markers: SeriesMarker<Time>[] = useMemo(() => (d?.trades ?? []).flatMap((t: any) => {
    const m: SeriesMarker<Time>[] = [];
    const e = istEpoch(t.entry_time), x = istEpoch(t.exit_time);
    if (e) m.push({ time: (Math.floor(e / 300) * 300) as Time, position: t.side === "buy" ? "belowBar" : "aboveBar",
      color: "#22d3ee", shape: t.side === "buy" ? "arrowUp" : "arrowDown", text: `${t.side.toUpperCase()} ${px(t.entry_price)}` });
    if (x) m.push({ time: (Math.floor(x / 300) * 300) as Time, position: "aboveBar", color: t.net >= 0 ? "#10b981" : "#f43f5e",
      shape: "circle", text: `${STATUS[t.status]?.label ?? t.status}` });
    return m;
  }).sort((a: any, b: any) => a.time - b.time), [d]);

  const tradeDays = Array.from(new Set((trades.data ?? []).filter((t) => t.symbol === sym).map((t) => t.trade_date))).slice(0, 30);

  return (
    <>
      <PageHeader title="Charts" subtitle="Daily candles with the selected day's pivot levels, and the intraday session with suggested entry, target and stop.">
        <div className="flex flex-wrap items-center gap-2">
          <select className="input w-auto" value={sym} onChange={(e) => setSym(e.target.value)}>
            {symbols.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <Segmented value={method} onChange={setMethod} options={["classic", "fibonacci", "camarilla"].map((m) => ({ value: m, label: m[0].toUpperCase() + m.slice(1) }))} />
          <input type="date" className="input w-auto" value={day} onChange={(e) => setDay(e.target.value)} />
        </div>
      </PageHeader>
      {tradeDays.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-xs">
          <span className="label">Days with suggestions:</span>
          {tradeDays.map((t) => <button key={t} onClick={() => setDay(t)} className="btn-ghost !px-2 !py-1 text-xs">{dateFmt(t)}</button>)}
        </div>
      )}
      {q.isLoading ? <Loading h="h-[460px]" /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="grid gap-6">
          <Card title={<>{sym} · daily <Badge tone="violet">{dateFmt(d.day)}</Badge></>} hint="Pivot lines are computed from the previous session's high, low and close.">
            <CandleChart data={d.candles} lines={pivotLines} />
          </Card>
          <Card title={<span className="flex items-center gap-3">{sym} · intraday {dateFmt(d.day)} <LiveSpark symbol={sym} /></span>} hint="5-minute candles (60-minute when 5-minute data is not available). Cyan = entry, green = target, red = stop.">
            {d.intraday?.length ? (
              <>
                <CandleChart data={d.intraday} lines={[...pivotLines, ...tradeLines]} markers={markers} intraday height={460} />
                {d.trades?.map((t: any) => (
                  <div key={t.id} className="mt-3 text-xs text-slate-500">{setupName(t.setup)} · {STATUS[t.status]?.label} · net <b className="num">{t.net?.toFixed(0) ?? "—"}</b></div>
                ))}
              </>
            ) : <Empty icon={<CandlestickChart className="h-5 w-5" />} title="No intraday data for this day">yfinance keeps 5-minute data for 60 days and 60-minute data for ~2 years.</Empty>}
          </Card>
        </div>
      )}
    </>
  );
}
