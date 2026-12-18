import { BrainCircuit } from "lucide-react";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt, num } from "../lib/format";

const TONE: Record<string, string> = { promoted: "emerald", candidate: "slate", retired: "zinc", flagged: "amber" };

export default function Models() {
  const { data, isLoading, error } = useApi<any[]>("/api/models", { modeAware: false });
  if (isLoading) return <Loading h="h-96" />;
  if (error) return <ErrorBox error={error} />;
  return (
    <>
      <PageHeader title="Learning history" subtitle="Daily research refits are promoted only after comparable unseen-window, cost and uncertainty checks. A new refit still needs forward paper evidence." />
      <Card>
        {data!.length ? (
          <div className="overflow-x-auto"><table className="table-x">
            <thead><tr><th>Version</th><th>Created</th><th>Status</th><th>Training data</th><th>Training rows</th><th>Val AUC</th><th>Val Brier</th><th>Baseline</th><th>ECE</th><th>Comparison</th><th>Policy proxy net / stressed</th><th>Reason</th></tr></thead>
            <tbody>{data!.map((m) => {
              const v = m.metrics?.validation ?? m.metrics?.dev_walk_forward ?? {};
              return (
                <tr key={m.version}>
                  <td className="num text-xs font-medium text-slate-900 dark:text-white">{m.version}</td>
                  <td className="num text-xs">{dateFmt(m.created_at?.slice(0, 10))}</td>
                  <td><Badge tone={TONE[m.status]} dot={m.status === "promoted"}>{m.status}</Badge></td>
                  <td className="num text-xs">{dateFmt(m.train_from)} → {dateFmt(m.train_to)}</td>
                  <td className="num">{m.n_train?.toLocaleString("en-IN")}</td>
                  <td className="num">{num(v.auc, 3)}</td>
                  <td className="num">{num(v.brier, 4)}</td>
                  <td className="num text-slate-400">{num(v.brier_baseline, 4)}</td>
                  <td className="num">{num(v.ece, 3)}</td>
                  <td className="max-w-xs whitespace-normal text-xs">{v.incumbent_comparison?.comparable ? `Same window: ${v.window_from} → ${v.window_to}` : v.incumbent_comparison?.reason ?? "Legacy / not comparable"}</td>
                  <td className="num text-xs">{num(v.policy?.total_net)} / {num(v.policy?.stressed_net)}<div className="text-slate-400">{v.policy?.n ?? 0} selections / {v.policy?.days ?? 0} days</div></td>
                  <td className="max-w-md whitespace-normal text-xs text-slate-500">{m.status_reason}</td>
                </tr>);
            })}</tbody>
          </table></div>
        ) : <Empty icon={<BrainCircuit className="h-5 w-5" />} title="No model versions yet" />}
      </Card>
      <p className="mt-4 text-xs text-slate-500">Research gate: chronological validation skill and calibration; incumbent comparison only on the same window unseen at training and promotion; positive cost-aware proxy under daily-cluster uncertainty and extra execution drag; drawdown and sample gates. Missing comparable evidence defers promotion, not paper trading. Triggered-candidate proxy results are not executable portfolio returns. The final full-data refit has not itself been tested on that window.</p>
    </>
  );
}
