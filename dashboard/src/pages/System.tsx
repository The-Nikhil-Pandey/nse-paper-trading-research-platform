import { CheckCircle2, CircleAlert, Database, Plug, Receipt } from "lucide-react";
import { Badge, Card, ErrorBox, Loading, PageHeader, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt } from "../lib/format";

const TONE: Record<string, string> = { success: "emerald", failed: "rose", running: "violet", skipped: "zinc" };

export default function System() {
  const { data: h, isLoading, error } = useApi<any>("/api/health", { modeAware: false, refetch: 60_000 });
  if (isLoading) return <Loading h="h-96" />;
  if (error) return <ErrorBox error={error} />;
  return (
    <>
      <PageHeader title="System health" subtitle="Scheduled jobs, data freshness and the active data provider / cost calculator." />
      <div className={`glass mb-6 flex items-center gap-3 p-4 ${h.ok ? "ring-1 ring-emerald-500/30" : "ring-1 ring-amber-500/40"}`}>
        {h.ok ? <CheckCircle2 className="h-5 w-5 text-emerald-500" /> : <CircleAlert className="h-5 w-5 text-amber-500" />}
        <div className="text-sm">{h.ok ? "All systems normal." : <ul className="list-disc pl-4">{h.problems.map((p: string) => <li key={p}>{p}</li>)}</ul>}</div>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Data provider" icon={<Plug className="h-4 w-4" />} value={h.provider} sub="switch: data.provider in config" />
        <Stat label="Cost calculator" icon={<Receipt className="h-4 w-4" />} value={h.cost_calculator} sub="switch: costs.calculator in config" />
        {Object.entries(h.data_freshness_5m ?? {}).map(([s, d]: any) => (
          <Stat key={s} label={`${s} data`} icon={<Database className="h-4 w-4" />} value={dateFmt(d)} sub="latest 5-minute bar" />
        ))}
      </div>
      <div className="mt-6 grid gap-6 xl:grid-cols-3">
        <Card title="Scheduled jobs">
          <ul className="space-y-3 text-sm">{Object.entries(h.jobs ?? {}).map(([k, j]: any) => (
            <li key={k} className="flex items-center justify-between gap-3">
              <span className="font-medium capitalize">{k}</span>
              <span className="flex items-center gap-2 text-xs text-slate-500">{j.last_run_date ? dateFmt(j.last_run_date) : "never"}
                {j.last_status && <Badge tone={TONE[j.last_status]}>{j.last_status}</Badge>}</span>
            </li>))}</ul>
          <p className="mt-4 text-xs text-slate-500">Schedule (IST, Mon–Fri): premarket 08:30 · open 09:22 · intraday every 5 min · postmarket 16:05 · backup 23:00 daily.</p>
        </Card>
        <Card className="xl:col-span-2" title="Recent job runs">
          <div className="max-h-96 overflow-auto"><table className="table-x">
            <thead><tr><th>Job</th><th>Date</th><th>Status</th><th>Tries</th><th>Started</th><th>Error</th></tr></thead>
            <tbody>{(h.recent_jobs ?? []).map((j: any, i: number) => (
              <tr key={i}><td className="font-medium">{j.job}</td><td className="num text-xs">{dateFmt(j.date)}</td>
                <td><Badge tone={TONE[j.status]}>{j.status}</Badge></td><td className="num">{j.attempts}</td>
                <td className="num text-xs">{j.started ? new Date(j.started).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) : "—"}</td>
                <td className="max-w-xs truncate text-xs text-rose-500" title={j.error}>{j.error}</td></tr>
            ))}</tbody>
          </table></div>
        </Card>
      </div>
    </>
  );
}
