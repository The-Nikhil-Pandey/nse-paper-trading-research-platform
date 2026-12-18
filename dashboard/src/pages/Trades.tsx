import clsx from "clsx";
import { Download, ScrollText } from "lucide-react";
import { useState } from "react";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { modeUrl, useApi } from "../lib/api";
import { useMode } from "../lib/state";
import { dateFmt, inr, pct, pnlClass, px, setupName, STATUS, time } from "../lib/format";

export default function Trades() {
  const { mode } = useMode();
  const [f, setF] = useState({ start: "", end: "", symbol: "", side: "", outcome: "" });
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const { data, isLoading, error } = useApi<any[]>(`/api/trades${qs ? `?${qs}` : ""}`);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const total = (data ?? []).reduce((a, t) => a + (t.net ?? 0), 0);

  return (
    <>
      <PageHeader title="Trade log" subtitle="All recorded results, including timing-excluded history. Totals here are unfiltered recorded P&L; Overview/Performance exclude invalid timing.">
        <a className="btn" href={modeUrl(`/api/trades.csv${qs ? `?${qs}` : ""}`, mode)}><Download className="h-4 w-4" />Export CSV</a>
      </PageHeader>
      <Card className="mb-4">
        <div className="grid gap-3 sm:grid-cols-5">
          <div><div className="label mb-1">From</div><input type="date" className="input" value={f.start} onChange={set("start")} /></div>
          <div><div className="label mb-1">To</div><input type="date" className="input" value={f.end} onChange={set("end")} /></div>
          <div><div className="label mb-1">Stock</div><select className="input" value={f.symbol} onChange={set("symbol")}><option value="">All</option><option>HDFCBANK</option><option>INFY</option></select></div>
          <div><div className="label mb-1">Side</div><select className="input" value={f.side} onChange={set("side")}><option value="">All</option><option value="buy">Buy</option><option value="sell">Sell</option></select></div>
          <div><div className="label mb-1">Outcome</div><select className="input" value={f.outcome} onChange={set("outcome")}><option value="">All</option>{Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></div>
        </div>
      </Card>
      {isLoading ? <Loading h="h-80" /> : error ? <ErrorBox error={error} /> : (
        <Card title={`${data!.length} suggestions`} action={<span className={clsx("num text-sm font-semibold", pnlClass(total))}>{inr(total, true)}</span>}>
          {data!.length ? (
            <div className="overflow-x-auto">
              <table className="table-x">
                <thead><tr>{["Date", "Symbol", "Side", "Setup", "p", "Entry", "Target", "Stop", "Entered", "Exit", "Status", "Timing", "Costs", "Net"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
                <tbody>{data!.map((t) => (
                  <tr key={t.id} title={t.reason}>
                    <td className="num text-xs">{dateFmt(t.trade_date)}</td>
                    <td className="font-semibold text-slate-900 dark:text-white">{t.symbol}</td>
                    <td><Badge tone={t.side === "buy" ? "emerald" : "rose"}>{t.side.toUpperCase()}</Badge></td>
                    <td className="text-xs text-slate-500">{setupName(t.setup)}</td>
                    <td className="num">{pct(t.probability)}</td>
                    <td className="num">{px(t.entry)}</td><td className="num">{px(t.target)}</td><td className="num">{px(t.stop)}</td>
                    <td className="num text-xs">{t.entry_time ? `${time(t.entry_time)} @ ${px(t.entry_price)}` : "—"}</td>
                    <td className="num text-xs">{t.exit_time ? `${time(t.exit_time)} @ ${px(t.exit_price)}` : "—"}</td>
                    <td><Badge tone={STATUS[t.status]?.tone}>{STATUS[t.status]?.label}</Badge>{t.ambiguous && <Badge tone="amber" className="ml-1">ambiguous</Badge>}</td>
                    <td title={`Created: ${t.frozen_at ?? "unknown"}`}><Badge tone={t.timing_status === "pre_creation" || t.timing_status === "unknown" ? "amber" : "slate"}>{t.timing_status ?? "unknown"}</Badge></td>
                    <td className="num text-xs">{inr(t.costs)}</td>
                    <td className={clsx("num font-medium", pnlClass(t.net))}>{inr(t.net, true)}</td>
                  </tr>))}
                </tbody>
              </table>
            </div>
          ) : <Empty icon={<ScrollText className="h-5 w-5" />} title="No trades match these filters" />}
        </Card>
      )}
    </>
  );
}
