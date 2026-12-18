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
  const me = useApi<any>("/api/auth/me", { modeAware: false });
  const symbols = Array.from(new Set<string>([...(me.data?.symbols ?? []), ...(data ?? []).map(t => t.symbol)])).sort();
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
          <div><div className="label mb-1">Stock</div><select className="input" value={f.symbol} onChange={set("symbol")}><option value="">All</option>{symbols.map(symbol => <option key={symbol}>{symbol}</option>)}</select></div>
          <div><div className="label mb-1">Side</div><select className="input" value={f.side} onChange={set("side")}><option value="">All</option><option value="buy">Buy</option><option value="sell">Sell</option></select></div>
          <div><div className="label mb-1">Outcome</div><select className="input" value={f.outcome} onChange={set("outcome")}><option value="">All</option>{Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></div>
        </div>
      </Card>
      {isLoading ? <Loading h="h-80" /> : error ? <ErrorBox error={error} /> : (
        <Card title={`${data!.length} suggestions`} action={<span className={clsx("num text-sm font-semibold", pnlClass(total))}>{inr(total, true)}</span>}>
          {data!.length ? (
            <div className="overflow-x-auto">
              <table className="table-x">
                <thead><tr>{["Date", "Symbol", "Engine", "Side", "Setup", "p / basis", "Entry", "Target", "Stop", "Entered (accounting fill)", "Exit (accounting fill)", "Status", "Timing", "Fill model", "Slippage", "Fees", "Net"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
                <tbody>{data!.map((t) => (
                  <tr key={t.id} title={t.reason}>
                    <td className="num text-xs">{dateFmt(t.trade_date)}</td>
                    <td className="font-semibold text-slate-900 dark:text-white">{t.symbol}</td>
                    <td className="text-xs">{t.engine === "scalp_heuristic" ? "Rule scalp" : t.engine === "daily_ml" ? "Daily ML" : "Unknown"}</td>
                    <td><Badge tone={t.side === "buy" ? "emerald" : "rose"}>{t.side.toUpperCase()}</Badge></td>
                    <td className="text-xs text-slate-500">{setupName(t.setup)}</td>
                    <td className="num" title={t.probability_basis}>{pct(t.probability)}{t.probability_basis === "assumed_heuristic" && <span className="ml-1 text-xs text-amber-500">assumed</span>}</td>
                    <td className="num">{px(t.entry)}</td><td className="num">{px(t.target)}</td><td className="num">{px(t.stop)}</td>
                    <td className="num text-xs">{t.entry_time ? `${time(t.entry_time)} @ ${px(t.accounting_entry_price ?? t.entry_price)}` : "—"}</td>
                    <td className="num text-xs">{t.exit_time ? `${time(t.exit_time)} @ ${px(t.accounting_exit_price ?? t.exit_price)}` : "—"}</td>
                    <td><Badge tone={STATUS[t.status]?.tone}>{STATUS[t.status]?.label}</Badge>{t.ambiguous && <Badge tone="amber" className="ml-1">ambiguous</Badge>}</td>
                    <td title={`Created: ${t.frozen_at ?? "unknown"}`}><Badge tone={t.timing_status === "pre_creation" || t.timing_status === "unknown" ? "amber" : "slate"}>{t.timing_status ?? "unknown"}</Badge></td>
                    <td className="text-xs" title={`Cost profile: ${t.cost_version ?? "not recorded"}; reconciliation error: ${t.pnl_reconciliation_error ?? "unknown"}`}>{t.fill_model ?? "legacy/unversioned"}</td>
                    <td className="num text-xs">{t.slippage_cost == null ? "not recorded" : inr(t.slippage_cost)}</td>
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
