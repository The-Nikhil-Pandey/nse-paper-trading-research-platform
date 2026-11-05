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
      <PageHeader title="Learning history" subtitle="A new model is trained every trading morning. It replaces the current one only if it passes the validation gate." />
      <Card>
        {data!.length ? (
          <div className="overflow-x-auto"><table className="table-x">
            <thead><tr><th>Version</th><th>Created</th><th>Status</th><th>Training data</th><th>Trades</th><th>Val AUC</th><th>Val Brier</th><th>Baseline</th><th>Reason</th></tr></thead>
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
                  <td className="max-w-md whitespace-normal text-xs text-slate-500">{m.status_reason}</td>
                </tr>);
            })}</tbody>
          </table></div>
        ) : <Empty icon={<BrainCircuit className="h-5 w-5" />} title="No model versions yet" />}
      </Card>
      <p className="mt-4 text-xs text-slate-500">Gate: challenger must beat the base-rate Brier score on the last 40 unseen trading days, must not be worse than the promoted model by more than 0.01, needs ≥ 100 validation trades, and its training set must not shrink by more than 10%. Lower Brier is better.</p>
    </>
  );
}
