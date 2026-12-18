import { BarChart3 } from "lucide-react";
import { Area, Bar, BarChart, Cell, ComposedChart, CartesianGrid, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { axisProps, ChartTip, useChartColors } from "../components/charts";
import { Card, Empty, ErrorBox, Loading, PageHeader, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { inr, num, pct, pnlClass } from "../lib/format";

export default function Performance() {
  const { data: d, isLoading, error } = useApi<any>("/api/performance");
  const c = useChartColors();
  if (isLoading) return <Loading h="h-96" />;
  if (error) return <ErrorBox error={error} />;
  const m = d.metrics;
  const integrity = <div className="glass mb-4 p-4 text-sm text-slate-500">Timing-eligible fills only: entry at/after suggestion creation. Recorded total: {inr(d.integrity?.recorded_net, true)} · excluded: {d.integrity?.excluded_trades ?? 0} trades, {inr(d.integrity?.excluded_net, true)}. All records remain in Trade log. This timing check does not prove executable profit.</div>;
  const engines = <Card title="Daily ML vs rule-based scalp" className="mb-6">
    <p className="mb-3 text-xs text-slate-500">Timing-eligible closed paper trades only. Scalp p=55% is an unvalidated assumption, not learned confidence. Compare execution cohorts below before attributing improvement to a strategy.</p>
    <div className="overflow-x-auto"><table className="table-x">
      <thead><tr>{["Engine", "Trades", "Gross after slippage", "Fees", "Net", "Net-positive", "Target hits", "Max drawdown", "Timing excluded"].map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{(d.by_engine ?? []).map((r: any) => <tr key={r.engine}>
        <td>{r.engine === "daily_ml" ? "Daily ML" : r.engine === "scalp_heuristic" ? "Rule-based scalp" : "Unknown"}</td>
        <td className="num">{r.metrics.trades}</td><td className="num">{inr(r.metrics.total_gross ?? 0, true)}</td>
        <td className="num">{inr(r.metrics.total_costs ?? 0)}</td><td className={`num ${pnlClass(r.metrics.total_net ?? 0)}`}>{inr(r.metrics.total_net ?? 0, true)}</td>
        <td className="num">{pct(r.metrics.profitable_rate)}</td><td className="num">{pct(r.metrics.win_rate)}</td>
        <td className="num">{inr(r.metrics.max_drawdown)}</td><td className="num">{r.excluded_trades}</td>
      </tr>)}</tbody>
    </table></div>
  </Card>;
  if (!m.trades) return (<><PageHeader title="Performance" />{integrity}{engines}<Card><Empty icon={<BarChart3 className="h-5 w-5" />} title="No timing-eligible closed trades yet">Recorded trades with missing or pre-creation entry timestamps are excluded.</Empty></Card></>);
  const inrTip = <ChartTip render={(p, l) => <><div className="font-medium">{l}</div>{p.map((x: any) => <div key={x.dataKey} className="num">{x.name}: {inr(x.value, true)}</div>)}</>} />;
  return (
    <>
      <PageHeader title="Performance" subtitle="Paper P&L after modeled fees and slippage; not evidence of executable or future profit." />
      {integrity}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-6">
        <Stat label="Net P&L" value={<span className={pnlClass(m.total_net)}>{inr(m.total_net, true)}</span>} sub={`${m.trades} trades`} />
        <Stat label="Target-hit rate" value={pct(m.win_rate)} sub={`CI ${pct(m.win_rate_ci95?.[0])}–${pct(m.win_rate_ci95?.[1])}`} hint="95% Wilson confidence interval." />
        <Stat label="Profit factor" value={num(m.profit_factor)} hint="Sum of positive net results ÷ absolute sum of negative net results." />
        <Stat label="Avg win / loss" value={<span className="text-base">{inr(m.avg_win)} / {inr(m.avg_loss)}</span>} hint="A high win rate with small wins and big losses can still lose money." />
        <Stat label="Max drawdown" value={<span className="text-rose-500">{inr(m.max_drawdown)}</span>} hint="Largest fall from a previous equity peak." />
        <Stat label="Modeled fees" value={inr(m.total_costs)} sub={`p-value ${num(m.p_value_mean_net_gt_0, 3)}`} hint="One-sided t-test. Correlated trades and selection can overstate evidence; no sample count guarantees an edge." />
      </div>
      <div className="mt-6">{engines}</div>
      <div className="mb-6 grid gap-6 xl:grid-cols-2">
        <Card title="Execution cohorts">
          <p className="mb-3 text-xs text-slate-500">New live fills: trade through limits, no favorable gap bonus, adverse stop/time slippage. Legacy results are retained, not re-simulated. Both still assume sufficient liquidity; queue, spread and partial fills are not observed.</p>
          <table className="table-x"><thead><tr><th>Model</th><th>Trades</th><th>Ambiguous</th><th>Fees</th><th>Net</th></tr></thead>
            <tbody>{(d.by_fill_model ?? []).map((r: any) => <tr key={`${r.fill_model}-${r.resolution}`}><td>{r.fill_model} · {r.resolution}</td><td>{r.trades}</td><td>{r.ambiguous}</td><td>{inr(r.costs)}</td><td className={pnlClass(r.net)}>{inr(r.net, true)}</td></tr>)}</tbody>
          </table>
          <p className="mt-3 text-xs text-slate-500">Current fee profile: {d.cost_model?.version}. Public NSE equity intraday schedule checked, not reconciled to your account's contract notes. Slippage is assumed, not measured.</p>
        </Card>
        <Card title="Additional execution-drag sensitivity">
          <p className="mb-3 text-xs text-slate-500">Incremental drag on both legs of {d.execution_stress?.covered_trades ?? 0} trades; {d.execution_stress?.excluded_trades ?? 0} missing-price trades excluded. Fees unchanged. This is a stress scenario, not a fill forecast.</p>
          <table className="table-x"><thead><tr><th>Extra bps / leg</th><th>Additional drag</th><th>Net after drag</th></tr></thead>
            <tbody>{(d.execution_stress?.scenarios ?? []).map((r: any) => <tr key={r.extra_bps_per_leg}><td>{r.extra_bps_per_leg}</td><td>{inr(r.additional_drag)}</td><td className={pnlClass(r.net)}>{inr(r.net, true)}</td></tr>)}</tbody>
          </table>
        </Card>
      </div>
      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Card title="Daily close equity & drawdown">
          <div className="h-72"><ResponsiveContainer>
            <ComposedChart data={d.equity}>
              <defs><linearGradient id="dd" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={c.loss} stopOpacity={0} /><stop offset="100%" stopColor={c.loss} stopOpacity={0.35} /></linearGradient></defs>
              <CartesianGrid stroke={c.grid} vertical={false} />
              <XAxis dataKey="trade_date" {...axisProps(c)} tickFormatter={(v) => v.slice(5)} />
              <YAxis {...axisProps(c)} width={60} />
              <Tooltip content={inrTip} />
              <Area dataKey="drawdown" name="Drawdown" stroke={c.loss} fill="url(#dd)" />
              <Line dataKey="equity" name="Equity" stroke={c.violet} strokeWidth={2.2} dot={false} />
            </ComposedChart>
          </ResponsiveContainer></div>
        </Card>
        <Card title="Daily P&L">
          <div className="h-72"><ResponsiveContainer>
            <BarChart data={d.daily}>
              <CartesianGrid stroke={c.grid} vertical={false} />
              <XAxis dataKey="trade_date" {...axisProps(c)} tickFormatter={(v) => v.slice(5)} />
              <YAxis {...axisProps(c)} width={60} />
              <Tooltip content={inrTip} cursor={{ fill: c.grid }} />
              <Bar dataKey="net" name="Net" radius={[6, 6, 0, 0]}>{d.daily.map((r: any, i: number) => <Cell key={i} fill={r.net >= 0 ? c.profit : c.loss} />)}</Bar>
            </BarChart>
          </ResponsiveContainer></div>
        </Card>
        <Card title="Weekly P&L">
          <div className="h-64"><ResponsiveContainer>
            <BarChart data={d.weekly}>
              <CartesianGrid stroke={c.grid} vertical={false} />
              <XAxis dataKey="week" {...axisProps(c)} tickFormatter={(v) => v.slice(5)} />
              <YAxis {...axisProps(c)} width={60} />
              <Tooltip content={inrTip} cursor={{ fill: c.grid }} />
              <Bar dataKey="net" name="Net" radius={[6, 6, 0, 0]}>{d.weekly.map((r: any, i: number) => <Cell key={i} fill={r.net >= 0 ? c.profit : c.loss} />)}</Bar>
            </BarChart>
          </ResponsiveContainer></div>
        </Card>
        <Card title="Monthly P&L">
          <div className="h-64"><ResponsiveContainer>
            <BarChart data={d.monthly ?? []}>
              <CartesianGrid stroke={c.grid} vertical={false} />
              <XAxis dataKey="month" {...axisProps(c)} tickFormatter={(v) => v.slice(0, 7)} />
              <YAxis {...axisProps(c)} width={60} />
              <Tooltip content={inrTip} cursor={{ fill: c.grid }} />
              <Bar dataKey="net" name="Net" radius={[6, 6, 0, 0]}>{(d.monthly ?? []).map((r: any, i: number) => <Cell key={i} fill={r.net >= 0 ? c.profit : c.loss} />)}</Bar>
            </BarChart>
          </ResponsiveContainer></div>
        </Card>
        <Card title="By stock and setup">
          <table className="table-x">
            <thead><tr><th>Group</th><th>Trades</th><th>Win rate</th><th>Net</th></tr></thead>
            <tbody>{[...d.by_symbol.map((r: any) => ({ g: r.symbol, ...r })), ...d.by_setup.map((r: any) => ({ g: r.setup, ...r }))].map((r: any) => (
              <tr key={r.g}><td className="font-medium">{r.g}</td><td className="num">{r.trades}</td><td className="num">{pct(r.win_rate)}</td><td className={`num ${pnlClass(r.net)}`}>{inr(r.net, true)}</td></tr>
            ))}</tbody>
          </table>
        </Card>
      </div>
    </>
  );
}
