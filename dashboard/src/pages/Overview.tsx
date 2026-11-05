import { BrainCircuit, CircleOff, IndianRupee, Percent, Scale, Sparkles, Target } from "lucide-react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { axisProps, ChartTip, useChartColors } from "../components/charts";
import SuggestionCard from "../components/SuggestionCard";
import { Card, Empty, ErrorBox, Loading, PageHeader, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt, inr, num, pct, pnlClass } from "../lib/format";

export default function Overview() {
  const { data: d, isLoading, error } = useApi<any>("/api/overview", { refetch: 60_000 });
  const c = useChartColors();
  if (isLoading) return <div className="grid gap-4 md:grid-cols-3"><Loading /><Loading /><Loading /></div>;
  if (error) return <ErrorBox error={error} />;
  const th = d.thresholds?.min_probability ?? 0.7;
  const dec = d.decision;
  return (
    <>
      <PageHeader title={`Overview · ${dateFmt(d.day)}`}
        subtitle={`Abstain-by-default: a trade is suggested only when p ≥ ${pct(th)} and net expected profit ≥ ${inr(d.thresholds?.min_net_expected_profit)} after all costs.`} />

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

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <Stat label="Paper P&L" icon={<IndianRupee className="h-4 w-4" />} value={<span className={pnlClass(d.cum_net)}>{inr(d.cum_net, true)}</span>}
          sub="cumulative, after all costs" hint="Sum of realized net profit of all filled paper trades, after brokerage, STT, exchange, SEBI, stamp duty, GST and slippage." />
        <Stat label="Win rate" icon={<Percent className="h-4 w-4" />} value={pct(d.win_rate)}
          sub={d.win_rate_ci95 ? `95% CI ${pct(d.win_rate_ci95[0])}–${pct(d.win_rate_ci95[1])}` : "no trades yet"}
          hint="Share of filled trades that hit the target first. The confidence interval shows how uncertain this is with the current sample size." />
        <Stat label="Paper trades" icon={<Target className="h-4 w-4" />} value={d.trades ?? 0} sub={`${d.days_tracked ?? 0} days tracked`}
          hint="Filled paper trades (target, stop or time exit). Expired suggestions are not counted." />
        <Stat label="Profit factor" icon={<Scale className="h-4 w-4" />} value={d.trades ? num(d.profit_factor) : "—"}
          sub={d.avg_net != null ? `avg ${inr(d.avg_net, true)} / trade` : "—"} hint="Gross profits ÷ gross losses after costs. Above 1 means winners outweigh losers." />
        <Stat label="Model" icon={<BrainCircuit className="h-4 w-4" />} value={d.model?.val_auc ? `AUC ${num(d.model.val_auc)}` : "—"}
          sub={d.model ? `trained to ${dateFmt(d.model.train_to)}` : "no promoted model"}
          hint="AUC on the last 40 unseen trading days at training time. 0.5 = random, 1.0 = perfect ranking." />
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <h2 className="label">Suggestions for {dateFmt(d.day)}</h2>
          {d.suggestions.length ? d.suggestions.map((s: any) => <SuggestionCard key={s.id} s={s} threshold={th} />)
            : <div className="glass"><Empty icon={<CircleOff className="h-5 w-5" />} title="Nothing qualified">Taking fewer, higher-quality trades is the intended behaviour.</Empty></div>}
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
