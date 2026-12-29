import { Activity, CandlestickChart, IndianRupee } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import CandleChart from "../components/CandleChart";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, Segmented, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt, inr, pct, px, pnlClass } from "../lib/format";

interface FnoQ { exchange_ts: number; received_ts: number; price: number; }
interface Bucket { ts: number; o: number; h: number; l: number; c: number; n: number; partial?: boolean; }

const TFS = [{ v: "1", label: "1m" }, { v: "5", label: "5m" }, { v: "15", label: "15m" }, { v: "30", label: "30m" }, { v: "60", label: "60m" }];
const IST_OFFSET = 5.5 * 3600;
const SESSION_OPEN_IST = 9 * 3600 + 15 * 60;

function useFnoLive() {
  const [st, setSt] = useState<{ connected: boolean; quotes: Record<string, FnoQ>; bars: Record<string, Bucket[]>; positions: any[];
    day: string | null; partialMinutes: number; restored: number }>
    ({ connected: false, quotes: {}, bars: {}, positions: [], day: null, partialMinutes: 0, restored: 0 });
  const wsRef = useRef<WebSocket | null>(null);
  useEffect(() => {
    let stopped = false, retry: ReturnType<typeof setTimeout> | null = null;
    const open = () => {
      const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/fno/live`);
      wsRef.current = ws;
      ws.onmessage = (e) => {
        try {
          const d = JSON.parse(e.data);
          setSt((p) => ({ connected: !!d.connected, quotes: d.quotes ?? {}, bars: d.bars ?? p.bars,
                          positions: d.positions ?? p.positions, day: d.day ?? null,
                          partialMinutes: d.partial_minutes ?? 0, restored: d.restored_buckets ?? 0 }));
        } catch { /* ignore */ }
      };
      ws.onclose = () => { setSt((p) => ({ ...p, connected: false, quotes: {} })); if (!stopped) retry = setTimeout(open, 3000); };
      ws.onerror = () => ws.close();
    };
    open();
    return () => { stopped = true; if (retry) clearTimeout(retry); wsRef.current?.close(); };
  }, []);
  return st;
}

function aggregate(candles: any[], tfMin: number) {
  const tf = tfMin * 60;
  const slots = new Map<number, any>();
  for (const c of [...candles].sort((a, b) => a.time - b.time)) {
    const rel = ((c.time - SESSION_OPEN_IST) % 86400 + 86400) % 86400;
    const bucket = c.time - (rel % tf);
    const s = slots.get(bucket);
    if (s) {
      s.valid = s.valid && c.time === s.last + 60;
      s.high = Math.max(s.high, c.high); s.low = Math.min(s.low, c.low); s.close = c.close;
      s.last = c.time; s.count += 1;
    } else slots.set(bucket, { time: bucket, open: c.open, high: c.high, low: c.low, close: c.close,
                              last: c.time, count: 1, valid: c.time === bucket });
  }
  const latest = Math.max(...slots.keys());
  return [...slots.values()].filter((s) => s.valid && (s.time === latest || s.count === tfMin))
    .map(({ time, open, high, low, close }) => ({ time, open, high, low, close })).sort((a, b) => a.time - b.time);
}

function TradeLog({ title, day }: { title: string; day?: string }) {
  const [page, setPage] = useState(0);
  const size = 15;
  const q = useApi<any[]>(`/api/fno/trades?limit=${size + 1}&offset=${page * size}${day ? `&start=${day}&end=${day}` : ""}`,
    { modeAware: false, refetch: 15_000 });
  useEffect(() => setPage(0), [day]);
  return <Card title={title} hint="Latest first. Target hit describes the exit trigger, not a net-profit guarantee.">
    {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : <>
      {(q.data ?? []).length ? <div className="overflow-x-auto"><table className="table-x">
        <thead><tr><th>Date</th><th>Contract</th><th>Side</th><th>Status</th><th>Gross</th><th>Costs</th><th>Net</th></tr></thead>
        <tbody>{(q.data ?? []).slice(0, size).map((t: any) => <tr key={t.id}>
          <td className="whitespace-nowrap">{dateFmt(t.trade_date)}</td>
          <td className="font-medium">{t.contract}</td>
          <td className={t.side === "buy" ? "text-emerald-500" : "text-rose-500"}>{t.side.toUpperCase()}</td>
          <td>{t.status}</td>
          <td className="num">{t.gross != null ? inr(t.gross, true) : "—"}</td>
          <td className="num">{t.costs != null ? inr(t.costs) : "—"}</td>
          <td className={`num ${pnlClass(t.net)}`}>{t.net != null ? inr(t.net, true) : "—"}</td>
        </tr>)}</tbody>
      </table></div> : <Empty title="No trades in this period" />}
      <div className="mt-3 flex items-center justify-between gap-3">
        <button className="btn-ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
        <span className="text-xs">Page {page + 1}</span>
        <button className="btn-ghost" disabled={(q.data?.length ?? 0) <= size} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </>}
  </Card>;
}

export default function Fno() {
  const ov = useApi<any>("/api/fno/overview", { modeAware: false, refetch: 60_000 });
  const tr = useApi<any[]>("/api/fno/trades", { modeAware: false, refetch: 60_000 });
  const live = useFnoLive();
  const contracts = Object.keys(live.bars).sort();
  const [sym, setSym] = useState("");
  const [tf, setTf] = useState("5");
  const active = contracts.includes(sym) ? sym : contracts[0] || "";

  const candles = useMemo(() => aggregate(
    (live.bars[active] ?? []).filter((b) => !b.partial).map((b) => ({ time: b.ts + IST_OFFSET, open: b.o, high: b.h, low: b.l, close: b.c })),
    Number(tf)), [live.bars, active, tf]);

  if (ov.isLoading) return <div className="grid gap-4 md:grid-cols-3"><Loading /><Loading /><Loading /></div>;
  if (ov.error) return <ErrorBox error={ov.error} />;
  const d = ov.data;

  const mtm = (t: any) => {
    const q = live.quotes[t.contract]?.price;
    if (!live.connected || q == null || t.entry_price == null) return null;
    return (t.side === "buy" ? 1 : -1) * (q - t.entry_price) * t.qty_units;
  };
  const openRows = (live.positions.length ? live.positions : (tr.data ?? []).filter((t) => t.status === "entered" || t.status === "waiting"))
    .map((t) => ({ t, ltp: live.quotes[t.contract]?.price, m: mtm(t) }));
  const totalMtm = openRows.reduce((s, r) => s + (r.m ?? 0), 0);

  return (
    <>
      <PageHeader title="F&O scalping · futures" subtitle="Separate paper engine on the futures tick feed: ORB + VWAP setups, tick exits, margin-aware lot sizing. No real orders.">
        <Badge tone={live.connected ? "emerald" : "zinc"} dot={live.connected}>{live.connected ? "F&O feed live" : "feed offline"}</Badge>
      </PageHeader>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Today" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.period_pnl?.today)}>{inr(d.period_pnl?.today, true)}</span>}
          sub={`${d.today?.trades ?? 0} closed · ${d.today?.wins ?? 0} win · ${d.today?.open ?? 0} open · ${d.today?.waiting ?? 0} waiting`} />
        <Stat label="This week" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.period_pnl?.week)}>{inr(d.period_pnl?.week, true)}</span>} />
        <Stat label="This month" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.period_pnl?.month)}>{inr(d.period_pnl?.month, true)}</span>} />
        <Stat label="Total F&O P&L" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.total?.net)}>{inr(d.total?.net, true)}</span>}
          sub={`${d.total?.trades ?? 0} trades · win rate ${d.total?.win_rate != null ? pct(d.total.win_rate) : "—"}`} />
      </div>

      {d.evidence && <div className="mt-3 text-xs text-slate-500">
        Recorded P&L above retains all history. Timing/accounting-eligible closed trades: {d.evidence.trades}
        {" · "}net {inr(d.evidence.net, true)} · excluded closed trades: {d.evidence.excluded_closed}.
        {" "}Current policy cohort: {d.evidence.current_cohort?.trades ?? 0} trades;
        learning applies additional feature/session checks. Eligibility is not proof of executable profitability.
      </div>}

      {d.learning && <div className="mt-3 text-xs text-slate-500">
        F&O probability model: {d.learning.status === "active" ? `active #${d.learning.active_model_id}` : "not ready — existing paper rules remain in use"}.
        {" "}Latest training: {d.learning.latest_run?.reason ?? "not trained"}
        {d.learning.latest_run?.sessions != null && ` · ${d.learning.latest_run.sessions}/${d.learning.latest_run.required_sessions} sessions`}.
        {" "}Predicts net-positive paper outcomes, not guaranteed target hits or future profit.
      </div>}

      {openRows.length > 0 && (
        <div className="mt-4">
          <Card title={<span className="flex items-center gap-2"><Activity className="h-4 w-4 text-emerald-500" />Live F&O positions
            <span className={`num text-sm font-semibold ${pnlClass(totalMtm)}`}>{inr(totalMtm, true)}</span></span>}
            hint="Marked to futures LTP every second, before remaining exit costs.">
            <div className="overflow-x-auto">
              <table className="table-x">
                <thead><tr><th>Contract</th><th>Side</th><th>Status</th><th>Lots</th><th>Entry</th><th>LTP</th><th>To target</th><th>To stop</th><th>MTM</th></tr></thead>
                <tbody>
                  {openRows.map(({ t, ltp, m }) => {
                    const dir = t.side === "buy" ? 1 : -1;
                    const toT = ltp != null && t.target ? (t.target - ltp) / ltp * 100 * dir : null;
                    const toS = ltp != null && t.stop ? (ltp - t.stop) / ltp * 100 * dir : null;
                    return (
                      <tr key={t.id}>
                        <td className="font-medium">{t.contract}<div className="text-[10px] text-slate-500">{t.underlying} · {t.setup}</div></td>
                        <td className={t.side === "buy" ? "text-emerald-500" : "text-rose-500"}>{t.side.toUpperCase()}</td>
                        <td className="text-slate-500">{t.status === "entered" ? "Open" : "Waiting"}</td>
                        <td className="num">{t.qty_lots}×{t.lot_size ?? "?"}</td>
                        <td className="num">{t.entry_price != null ? px(t.entry_price) : px(t.entry)}</td>
                        <td className="num">{ltp != null ? px(ltp) : "—"}</td>
                        <td className="num text-emerald-500">{toT != null ? `${toT.toFixed(2)}%` : "—"}</td>
                        <td className="num text-rose-500">{toS != null ? `${toS.toFixed(2)}%` : "—"}</td>
                        <td className={`num font-medium ${m != null ? pnlClass(m) : ""}`}>{m != null ? inr(m, true) : "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}

      <div className="mt-6 grid gap-6 xl:grid-cols-5">
        <Card className="xl:col-span-3" title={<span className="flex items-center gap-3"><CandlestickChart className="h-4 w-4" />{active || "contract"} · {live.day ? dateFmt(live.day) : "no session"} · {live.connected ? "live" : "saved"}</span>}
          hint={`Saved observed candles survive reconnects. Restored 1m buckets (all contracts): ${live.restored}; known feed-gap minutes: ${live.partialMinutes}. Incomplete/gapped buckets are omitted, not filled with invented prices. Volume weights are tick-frequency proxies, not exchange volume.`}>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <select className="input w-auto" value={active} onChange={(e) => setSym(e.target.value)}>
              {contracts.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <Segmented value={tf} onChange={setTf} options={TFS.map((t) => ({ value: t.v, label: t.label }))} />
          </div>
          {candles.length ? <CandleChart data={candles} intraday height={420} />
            : <Empty title="No ticks yet">Live candles appear when the F&O feed streams (market hours).</Empty>}
        </Card>

        <div className="space-y-4 xl:col-span-2">
          <Card title="Setup scoreboard" hint="Recorded paper results including excluded history. Shadow research is separate.">
            {(d.by_setup ?? []).length ? (
              <table className="table-x">
                <thead><tr><th>Setup</th><th>N</th><th>Wins</th><th>Net</th></tr></thead>
                <tbody>{d.by_setup.map((r: any) => (
                  <tr key={r.setup}><td>{r.setup}</td><td className="num">{r.n}</td>
                    <td className="num">{r.wins}</td><td className={`num ${pnlClass(r.net)}`}>{inr(r.net, true)}</td></tr>))}
                </tbody>
              </table>
            ) : <Empty title="No closed F&O trades" />}
          </Card>
          <TradeLog title="Today's F&O trades · IST" day={new Date(Date.now() + IST_OFFSET * 1000).toISOString().slice(0, 10)} />
          <TradeLog title="All-time F&O trades" />
          <Card title="Shadow research — separate from paper P&L"
            hint="Sampled opportunities: one active per underlying, setup cooldown applies. Tick gaps become incomplete, not invented fills. Shadow outcomes do not train the active probability model.">
            <div className="mb-3 text-xs text-slate-500">
              {Object.entries(d.shadow?.counts ?? {}).map(([status, n]) => `${status}: ${n}`).join(" · ") || "No shadow scenarios yet"}
            </div>
            {(d.shadow?.latest ?? []).length > 0 && <div className="overflow-x-auto"><table className="table-x">
              <thead><tr><th>Underlying</th><th>Gate</th><th>Shadow status</th><th>Shadow net</th></tr></thead>
              <tbody>{d.shadow.latest.map((r: any) => <tr key={r.id}>
                <td>{r.underlying}<div className="text-[10px] text-slate-500">{r.setup}</div></td>
                <td>{r.blocked_by}</td><td>{r.status}</td>
                <td className={`num ${pnlClass(r.net)}`}>{r.net != null ? inr(r.net, true) : "—"}</td>
              </tr>)}</tbody>
            </table></div>}
            <div className="mt-3 text-xs text-slate-500">
              Recovery needs 20 closed shadow scenarios across 5 sessions plus positive stressed evidence.
              Approval enables at most one paper attempt per setup/underlying per day; risk and ML gates still apply.
              {(d.shadow?.assessments ?? []).map((r: any, i: number) => <div key={`${r.underlying}-${r.setup}-${i}`} className="mt-1">
                Last assessed {dateFmt(r.asof)} · {r.underlying}/{r.setup}: {r.reason} ({r.samples} samples)
              </div>)}
            </div>
          </Card>
        </div>
      </div>
    </>
  );
}
