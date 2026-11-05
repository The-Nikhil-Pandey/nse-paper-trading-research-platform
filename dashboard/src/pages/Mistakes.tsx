import { TriangleAlert } from "lucide-react";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { axisProps, ChartTip, useChartColors } from "../components/charts";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt, inr, pct, pnlClass, setupName } from "../lib/format";

const FACTORS: Record<string, string> = {
  volatility: "Volatility", gap_bucket: "Gap at open", entry_time: "Entry time", level: "Pivot level",
  weekday: "Weekday", setup: "Setup", trend_bucket: "Trend", method: "Pivot method", symbol: "Stock",
};

export default function Mistakes() {
  const { data: d, isLoading, error } = useApi<any>("/api/mistakes");
  const c = useChartColors();
  const [factor, setFactor] = useState("entry_time");
  const rows = useMemo(() => (d?.patterns ?? []).filter((r: any) => r.factor === factor), [d, factor]);
  if (isLoading) return <Loading h="h-96" />;
  if (error) return <ErrorBox error={error} />;
  const overall = d.patterns?.[0]?.overall_win_rate;
  const flagged = (d.patterns ?? []).filter((r: any) => r.significant_worse || r.significant_better);
  return (
    <>
      <PageHeader title="Mistake analysis" subtitle="Where the model fails, measured on every triggered candidate. Only patterns whose 95% interval excludes the average are flagged." />
      <div className="grid gap-6 xl:grid-cols-5">
        <Card className="xl:col-span-3" title="Win rate by factor" hint="Bars: actual win rate. Dashes: the model's average prediction. Red = statistically worse than average, green = better."
          action={<select className="input w-auto !py-1 text-xs" value={factor} onChange={(e) => setFactor(e.target.value)}>{Object.entries(FACTORS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>}>
          {rows.length ? (
            <div className="h-80"><ResponsiveContainer>
              <BarChart data={rows}>
                <CartesianGrid stroke={c.grid} vertical={false} />
                <XAxis dataKey="value" {...axisProps(c)} />
                <YAxis {...axisProps(c)} tickFormatter={(v) => pct(v)} width={44} />
                <Tooltip cursor={{ fill: c.grid }} content={<ChartTip render={(p) => { const r = p[0].payload; return <><div className="font-medium">{FACTORS[factor]}: {r.value}</div><div>win rate {pct(r.win_rate, 1)} (CI {pct(r.ci_low)}–{pct(r.ci_high)})</div><div>model predicted {pct(r.avg_predicted, 1)} · n = {r.n}</div><div>avg net {inr(r.avg_net, true)}</div></>; }} />} />
                <Bar dataKey="win_rate" radius={[8, 8, 0, 0]}>{rows.map((r: any, i: number) => <Cell key={i} fill={r.significant_worse ? c.loss : r.significant_better ? c.profit : c.violet} />)}</Bar>
                <Bar dataKey="avg_predicted" fill={c.axis} fillOpacity={0.25} radius={[8, 8, 0, 0]} />
              </BarChart>
            </ResponsiveContainer></div>
          ) : <Empty icon={<TriangleAlert className="h-5 w-5" />} title="Not enough data for this factor yet" />}
          {overall != null && <div className="mt-2 text-xs text-slate-500">Average win rate across all triggered candidates: <b className="num">{pct(overall, 1)}</b></div>}
        </Card>
        <Card className="xl:col-span-2" title="Statistically clear patterns">
          {flagged.length ? <ul className="space-y-2.5">{flagged.map((r: any, i: number) => (
            <li key={i} className="flex items-start gap-3 text-sm">
              <Badge tone={r.significant_worse ? "rose" : "emerald"}>{r.significant_worse ? "worse" : "better"}</Badge>
              <span className="text-slate-600 dark:text-slate-300"><b>{FACTORS[r.factor] ?? r.factor}: {r.value}</b> wins {pct(r.win_rate)} vs {pct(r.overall_win_rate)} avg <span className="text-xs text-slate-400">(n={r.n})</span></span>
            </li>))}</ul> : <Empty title="No statistically clear pattern yet">More resolved trades are needed before patterns can be trusted.</Empty>}
          {Object.keys(d.tag_counts ?? {}).length > 0 && (
            <div className="mt-5"><div className="label mb-2">Tags on losing paper trades</div>
              <div className="flex flex-wrap gap-2">{Object.entries(d.tag_counts).map(([k, v]: any) => <Badge key={k} tone="amber">{k.replaceAll("_", " ")} · {v}</Badge>)}</div></div>
          )}
        </Card>
      </div>
      <Card className="mt-6" title="Biggest losers" hint="Every losing or ambiguous paper trade with the context the model saw.">
        {d.biggest_losers?.length ? (
          <div className="overflow-x-auto"><table className="table-x">
            <thead><tr><th>Date</th><th>Stock</th><th>Setup</th><th>p</th><th>Outcome</th><th>Net</th><th>Explanation</th></tr></thead>
            <tbody>{d.biggest_losers.map((m: any, i: number) => (
              <tr key={i}><td className="num text-xs">{dateFmt(m.trade_date)}</td><td className="font-medium">{m.symbol}</td><td className="text-xs">{setupName(m.setup)}</td>
                <td className="num">{pct(m.predicted_p)}</td><td><Badge tone={m.outcome === "stop" ? "rose" : "amber"}>{m.outcome}</Badge></td>
                <td className={`num ${pnlClass(m.net)}`}>{inr(m.net, true)}</td><td className="max-w-xl whitespace-normal text-xs text-slate-500">{m.explanation}</td></tr>
            ))}</tbody>
          </table></div>
        ) : <Empty title="No losing paper trades recorded yet" />}
      </Card>
    </>
  );
}
