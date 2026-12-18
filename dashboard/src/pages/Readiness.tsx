import clsx from "clsx";
import { CheckCircle2, CircleDashed, ShieldAlert, ShieldCheck, XCircle } from "lucide-react";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { useApi } from "../lib/api";
import { num } from "../lib/format";

const ICON = {
  pass: <CheckCircle2 className="h-5 w-5 text-emerald-500" />,
  fail: <XCircle className="h-5 w-5 text-rose-500" />,
  insufficient: <CircleDashed className="h-5 w-5 text-slate-400" />,
};

export default function Readiness() {
  const { data: r, isLoading, error } = useApi<any>("/api/readiness");
  if (isLoading) return <Loading h="h-96" />;
  if (error) return <ErrorBox error={error} />;
  const passed = r.items.filter((i: any) => i.status === "pass").length;
  return (
    <>
      <PageHeader title="Forward paper evidence" subtitle="Current model/rule and config cohorts only. Replay, legacy fills, incomplete days and unverified timing are excluded. No real-order execution." />
      <div className={clsx("glass relative mb-6 overflow-hidden p-6", r.ready ? "ring-1 ring-emerald-500/40" : "ring-1 ring-rose-500/20")}>
        <div className={clsx("pointer-events-none absolute -right-20 -top-20 h-60 w-60 rounded-full blur-3xl", r.ready ? "bg-emerald-500/20" : "bg-rose-500/10")} />
        <div className="flex flex-wrap items-center gap-5">
          <div className={clsx("grid h-14 w-14 place-items-center rounded-2xl", r.ready ? "bg-emerald-500/15 text-emerald-500" : "bg-rose-500/10 text-rose-400")}>
            {r.ready ? <ShieldCheck className="h-7 w-7" /> : <ShieldAlert className="h-7 w-7" />}
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-lg font-semibold text-slate-900 dark:text-white">{r.ready ? "Evidence checks passed" : "Paper-only: not execution-validated"}</div>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{r.message}</p>
          </div>
          <div className="text-right">
            <div className="num text-3xl font-semibold text-slate-900 dark:text-white">{passed}/{r.items.length}</div>
            <div className="label">checks passed</div>
          </div>
        </div>
        <div className="mt-5 h-2 overflow-hidden rounded-full bg-slate-200 dark:bg-white/10">
          <div className="h-full rounded-full bg-gradient-to-r from-violet-500 via-fuchsia-400 to-emerald-400 transition-all" style={{ width: `${(passed / r.items.length) * 100}%` }} />
        </div>
        <div className="mt-4 text-xs text-slate-500">
          Current-cohort paper thresholds: {r.paper_evidence_sufficient ? <b className="text-emerald-500">met; not executable proof</b>
            : <b>insufficient or failing</b>} · {r.n_trades} qualified historical-cohort trades · {r.forward?.excluded_trades ?? 0} excluded closed trades
        </div>
      </div>
      <Card className="mb-5">
        <div className="mb-3 font-medium">Current frozen-version / config cohorts</div>
        <div className="overflow-x-auto"><table className="table-x">
          <thead><tr><th>Engine / version</th><th>Trades / sessions</th><th>Net</th><th>Extra 3 bps net</th><th>Daily-cluster CI low / trade</th><th>ECE</th></tr></thead>
          <tbody>{(r.forward?.cohorts ?? []).filter((c: any) => c.current).map((c: any) => <tr key={`${c.engine}-${c.model_version}-${c.policy_hash}`}>
            <td className="text-xs">{c.engine}<div>{c.model_version}</div><div className="text-slate-400">{c.policy_hash.slice(0, 12)}</div></td>
            <td className="num">{c.evidence.n} / {c.evidence.days}</td><td className="num">{num(c.evidence.total_net)}</td>
            <td className="num">{num(c.evidence.stressed_net)}</td><td className="num">{num(c.evidence.avg_net_ci95?.[0])}</td><td className="num">{num(c.ece, 3)}</td>
          </tr>)}</tbody>
        </table></div>
        <p className="mt-3 text-xs text-slate-500">{r.forward?.basis}. No rows means insufficient qualified evidence. Scalp probability remains heuristic. Daily clustering does not eliminate cross-day dependence or multiple testing; spread and partial fills remain unvalidated.</p>
      </Card>
      <div className="grid gap-3">
        {r.items.map((i: any) => (
          <Card key={i.key} className="!p-4">
            <div className="flex flex-wrap items-start gap-4">
              <div className="pt-0.5">{ICON[i.status as keyof typeof ICON]}</div>
              <div className="min-w-0 flex-1">
                <div className="font-medium text-slate-900 dark:text-white">{i.label}</div>
                <p className="mt-0.5 text-xs leading-relaxed text-slate-500 dark:text-slate-400">{i.explain}</p>
              </div>
              <div className="text-right">
                <div className="num text-sm font-semibold text-slate-900 dark:text-white">{String(i.value)}</div>
                <div className="text-[11px] text-slate-500">need {i.requirement}</div>
              </div>
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}
