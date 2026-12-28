import { BrainCircuit, CircleOff, IndianRupee, Percent, Sparkles, Target } from "lucide-react";
import { Link } from "react-router";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { axisProps, ChartTip, useChartColors } from "../components/charts";
import LivePositions from "../components/LivePositions";
import SuggestionCard from "../components/SuggestionCard";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt, inr, num, pct, pnlClass } from "../lib/format";

const STATUS: Record<string, { label: string; tone: string }> = {
  target_hit: { label: "Target", tone: "emerald" },
  stop_hit: { label: "Stop", tone: "rose" },
  time_exit: { label: "Time exit", tone: "amber" },
  entered: { label: "Open", tone: "cyan" },
  waiting: { label: "Waiting", tone: "zinc" },
  expired: { label: "Expired", tone: "zinc" },
};

export default function Overview() {
  const { data: d, isLoading, error } = useApi<any>("/api/overview", { refetch: 60_000 });
  const { data: trades } = useApi<any[]>("/api/trades", { refetch: 60_000 });
  const c = useChartColors();
  if (isLoading) return <div className="grid gap-4 md:grid-cols-3"><Loading /><Loading /><Loading /></div>;
  if (error) return <ErrorBox error={error} />;
  const th = d.thresholds?.min_probability ?? 0.5;
  const dec = d.decision;
  const recent = (trades ?? []).slice(0, 10);
  return (
    <>
      <PageHeader title={`Overview · ${dateFmt(d.day)}`}
        subtitle={`Paper learning mode: the model may trade whenever p ≥ ${pct(th)} and expected profit after costs is ≥ ${inr(d.thresholds?.min_net_expected_profit)}.`} />

      <div className="glass mb-4 p-4 text-sm text-slate-500">
        P&amp;L and win rate below use timing-eligible fills only (entry at/after suggestion creation).
        Recorded total: {inr(d.integrity?.recorded_net, true)} · excluded: {d.integrity?.excluded_trades ?? 0} trades,
        {" "}{inr(d.integrity?.excluded_net, true)}. All records remain in Trade log. Timing eligibility alone does not prove executable profit.
      </div>
      <div className={`glass mb-6 flex items-start gap-4 p-5 ${dec?.status === "suggestions" ? "ring-1 ring-emerald-500/30" : ""}`}>
        <div className={`grid h-11 w-11 shrink-0 place-items-center rounded-2xl ${dec?.status === "suggestions" ? "bg-emerald-500/15 text-emerald-500" : "bg-violet-500/10 text-violet-400"}`}>
          {dec?.status === "suggestions" ? <Sparkles className="h-5 w-5" /> : <CircleOff className="h-5 w-5" />}
        </div>
        <div className="min-w-0">
          <div className="text-sm font-semibold text-slate-900 dark:text-white">
            {dec ? (dec.status === "suggestions" ? `${d.suggestions.length} paper suggestion(s) today` : "No trade today") : "Today's plan is not frozen yet"}
          </div>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            {dec ? dec.reason : "Suggestions are generated and frozen at ~09:22 IST on trading days, after the official open is known."}
          </p>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Today" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.period_pnl?.today)}>{inr(d.period_pnl?.today, true)}</span>}
          sub={`${d.today?.trades ?? 0} closed · ${d.today?.wins ?? 0} win · ${d.today?.open ?? 0} open`}
          hint="Net profit of today's paper trades after all costs, plus counts." />
        <Stat label="This week" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.period_pnl?.week)}>{inr(d.period_pnl?.week, true)}</span>}
          sub="Mon → today, after costs" hint="Sum of realized net P&L since Monday." />
        <Stat label="This month" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.period_pnl?.month)}>{inr(d.period_pnl?.month, true)}</span>}
          sub="1st → today, after costs" hint="Sum of realized net P&L since the 1st of this month." />
        <Stat label="Total paper P&L" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.cum_net)}>{inr(d.cum_net, true)}</span>}
          sub={`${d.trades ?? 0} trades · win rate ${d.win_rate != null ? pct(d.win_rate) : "—"}`}
          hint="All-time realized net P&L and win rate with its confidence interval." />
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <Stat label="Avg ML probability today" icon={<Percent className="h-4 w-4" />}
          value={d.today?.avg_confidence != null ? pct(d.today.avg_confidence) : "—"}
          sub="Daily ML only; heuristic scalp p excluded"
          hint="Average calibrated probability the model assigned to today's suggestions." />
        <Stat label="Model" icon={<BrainCircuit className="h-4 w-4" />} value={d.model?.val_auc ? `AUC ${num(d.model.val_auc)}` : "—"}
          sub={d.model ? `trained to ${dateFmt(d.model.train_to)}` : "no promoted model"}
          hint="AUC on the last 40 unseen trading days at training time. 0.5 = random, 1.0 = perfect ranking." />
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <LivePositions trades={trades ?? []} />
          <h2 className="label">Today's suggestions</h2>
          {d.suggestions.length ? d.suggestions.map((s: any) => <SuggestionCard key={s.id} s={s} threshold={th} />)
            : <div className="glass"><Empty icon={<CircleOff className="h-5 w-5" />} title="Nothing qualified">No setup cleared the rules today.</Empty></div>}

          <Card title="Recent paper trades" hint="Latest first. Full list and CSV export on the Trade log page.">
            {recent.length ? (
              <div className="overflow-x-auto">
                <table className="table-x">
                  <thead><tr><th>Date</th><th>Symbol</th><th>Side</th><th>Result</th><th>p</th><th>Net</th></tr></thead>
                  <tbody>
                    {recent.map((t: any) => {
                      const st = STATUS[t.status] ?? { label: t.status, tone: "zinc" };
                      return (
                        <tr key={t.id}>
                          <td className="whitespace-nowrap">{dateFmt(t.trade_date)}</td>
                          <td className="font-medium">{t.symbol}</td>
                          <td className={t.side === "buy" ? "text-emerald-500" : "text-rose-500"}>{t.side.toUpperCase()}</td>
                          <td><Badge tone={st.tone}>{st.label}</Badge></td>
                          <td className="num">{t.probability != null ? pct(t.probability) : "—"}</td>
                          <td className={`num ${pnlClass(t.net)}`}>{t.net != null ? inr(t.net, true) : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                <div className="mt-3 text-right"><Link to="/trades" className="text-xs text-violet-500 hover:underline">See all trades →</Link></div>
              </div>
            ) : <Empty icon={<Target className="h-5 w-5" />} title="No paper trades yet">Trades appear here once the first suggestion fills.</Empty>}
          </Card>
        </div>
        <Card className="xl:col-span-2" title="Equity curve" hint="Cumulative net P&L after costs, by day.">
          {d.equity?.length ? (
            <div className="h-72">
              <ResponsiveContainer>
                <AreaChart data={d.equity} margin={{ left: 0, right: 8, top: 8 }}>
                  <defs>
                    <linearGradient id="eq" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={c.violet} stopOpacity={0.45} /><stop offset="100%" stopColor={c.violet} stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke={c.grid} vertical={false} />
                  <XAxis dataKey="trade_date" {...axisProps(c)} tickFormatter={(v) => v.slice(5)} />
                  <YAxis {...axisProps(c)} width={56} tickFormatter={(v) => `₹${v}`} />
                  <Tooltip content={<ChartTip render={(p, l) => <><div className="font-medium">{l}</div><div className="num">{inr(p[0].value, true)}</div></>} />} />
                  <Area type="monotone" dataKey="equity" stroke={c.violet} strokeWidth={2} fill="url(#eq)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : <Empty title="No filled paper trades yet">The curve appears after the first trade is resolved.</Empty>}
        </Card>
      </div>
    </>
  );
}
