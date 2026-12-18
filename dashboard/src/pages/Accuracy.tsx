import { Gauge } from "lucide-react";
import { CartesianGrid, ComposedChart, ErrorBar, Line, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis, ZAxis } from "recharts";
import { axisProps, ChartTip, useChartColors } from "../components/charts";
import { Card, Empty, ErrorBox, Loading, PageHeader, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { num, pct } from "../lib/format";

export default function Accuracy() {
  const { data: d, isLoading, error } = useApi<any>("/api/calibration");
  const c = useChartColors();
  if (isLoading) return <Loading h="h-96" />;
  if (error) return <ErrorBox error={error} />;
  const pts = (d.candidates ?? []).map((r: any) => ({ ...r, err: [r.actual - r.ci_low, r.ci_high - r.actual] }));
  const diag = [{ predicted: 0, actual: 0 }, { predicted: 1, actual: 1 }];
  const ece = d.ece;
  return (
    <>
      <PageHeader title="Accuracy & calibration" subtitle="When the model says 70%, about 70% of those trades should win. Every number shows how many trades are behind it." />
      <div className="glass mb-4 p-4 text-sm text-slate-500">Daily ML only. Excludes {d.heuristic_candidates_excluded ?? 0} heuristic candidates and {d.heuristic_trades_excluded ?? 0} scalp trades: their assumed 55% is not a calibrated prediction.</div>
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Triggered candidates" value={d.n_candidates} hint="Every candidate setup that triggered, suggested or not. Calibration needs many samples, so it is measured on all of them." />
        <Stat label="Filled suggestions" value={d.n_trades} />
        <Stat label="Calibration error" value={ece != null ? num(ece, 3) : "—"} tone={ece != null && ece <= 0.05 ? "text-emerald-500" : "text-amber-500"}
          hint="Average gap between predicted and actual win rate across probability bins (weighted by count). Below 0.05 is good." />
      </div>
      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Card title="Predicted vs actual win rate" hint="Each dot is a probability bin; its size is the number of trades; the bar is the 95% confidence interval. The dashed line is perfect calibration.">
          {pts.length ? (
            <div className="h-80"><ResponsiveContainer>
              <ComposedChart margin={{ top: 10, right: 10 }}>
                <CartesianGrid stroke={c.grid} />
                <XAxis type="number" dataKey="predicted" domain={[0, 1]} {...axisProps(c)} tickFormatter={(v) => pct(v)} name="Predicted" />
                <YAxis type="number" dataKey="actual" domain={[0, 1]} {...axisProps(c)} tickFormatter={(v) => pct(v)} width={44} />
                <ZAxis type="number" dataKey="n" range={[40, 600]} />
                <Tooltip content={<ChartTip render={(p) => { const r = p[0].payload; return r.n ? <><div className="font-medium">bin {r.bin}</div><div>predicted {pct(r.predicted, 1)} · actual {pct(r.actual, 1)}</div><div>n = {r.n} · CI {pct(r.ci_low)}–{pct(r.ci_high)}</div></> : null; }} />} />
                <Line data={diag} dataKey="actual" stroke={c.axis} strokeDasharray="5 5" dot={false} isAnimationActive={false} />
                <Scatter data={pts} fill={c.violet} fillOpacity={0.75}><ErrorBar dataKey="err" direction="y" stroke={c.cyan} width={0} /></Scatter>
              </ComposedChart>
            </ResponsiveContainer></div>
          ) : <Empty icon={<Gauge className="h-5 w-5" />} title="Not enough resolved candidates yet" />}
        </Card>
        <Card title="Accuracy over time (weekly)" hint="Average predicted probability vs actual win rate per week, with the number of triggered candidates.">
          {d.over_time?.length ? (
            <div className="h-80"><ResponsiveContainer>
              <ComposedChart data={d.over_time}>
                <CartesianGrid stroke={c.grid} vertical={false} />
                <XAxis dataKey="week" {...axisProps(c)} tickFormatter={(v) => v.slice(5)} />
                <YAxis {...axisProps(c)} tickFormatter={(v) => pct(v)} width={44} domain={[0, "auto"]} />
                <Tooltip content={<ChartTip render={(p, l) => { const r = p[0].payload; return <><div className="font-medium">week of {l}</div><div>predicted {pct(r.avg_predicted, 1)} · actual {pct(r.actual, 1)}</div><div>n = {r.n} · Brier {num(r.brier, 3)}</div></>; }} />} />
                <Line dataKey="avg_predicted" name="Predicted" stroke={c.violet} strokeWidth={2} dot={false} />
                <Line dataKey="actual" name="Actual" stroke={c.profit} strokeWidth={2} dot={{ r: 2 }} />
              </ComposedChart>
            </ResponsiveContainer></div>
          ) : <Empty title="No weekly data yet" />}
        </Card>
      </div>
      <Card className="mt-6" title="Calibration table">
        <div className="overflow-x-auto"><table className="table-x">
          <thead><tr><th>Probability bin</th><th>Trades (n)</th><th>Predicted</th><th>Actual</th><th>95% CI</th><th>Gap</th></tr></thead>
          <tbody>{pts.map((r: any) => (
            <tr key={r.bin}><td>{r.bin}</td><td className="num">{r.n}</td><td className="num">{pct(r.predicted, 1)}</td><td className="num">{pct(r.actual, 1)}</td>
              <td className="num text-xs">{pct(r.ci_low)}–{pct(r.ci_high)}</td>
              <td className={`num ${Math.abs(r.predicted - r.actual) > 0.05 ? "text-amber-500" : "text-emerald-500"}`}>{((r.predicted - r.actual) * 100).toFixed(1)} pts</td></tr>
          ))}</tbody>
        </table></div>
      </Card>
    </>
  );
}
