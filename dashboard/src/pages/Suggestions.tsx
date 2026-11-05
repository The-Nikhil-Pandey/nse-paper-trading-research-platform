import clsx from "clsx";
import { CircleOff } from "lucide-react";
import { Fragment, useState } from "react";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, ProbBar } from "../components/ui";
import { useApi } from "../lib/api";
import { dateFmt, inr, pnlClass, px, setupName, STATUS, time } from "../lib/format";

export default function Suggestions() {
  const { data, isLoading, error } = useApi<any>("/api/suggestions", { refetch: 60_000 });
  const [open, setOpen] = useState<number | null>(null);
  if (isLoading) return <Loading h="h-80" />;
  if (error) return <ErrorBox error={error} />;
  const items = data.items ?? [];
  return (
    <>
      <PageHeader title="Today's suggestions" subtitle={`Frozen plan for ${dateFmt(data.day)} · status refreshes every minute during market hours`} />
      <Card>
        {items.length ? (
          <div className="overflow-x-auto">
            <table className="table-x">
              <thead><tr>{["Symbol", "Side", "Setup", "Entry", "Target", "Stop", "R:R", "Probability", "Net EV", "Valid", "Status", "Realized"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
              <tbody>
                {items.map((s: any) => {
                  const st = STATUS[s.status] ?? STATUS.waiting;
                  return (
                    <Fragment key={s.id}>
                      <tr className="cursor-pointer" onClick={() => setOpen(open === s.id ? null : s.id)}>
                        <td className="font-semibold text-slate-900 dark:text-white">{s.symbol}</td>
                        <td><Badge tone={s.side === "buy" ? "emerald" : "rose"}>{s.side.toUpperCase()}</Badge></td>
                        <td className="text-xs text-slate-500">{setupName(s.setup)}</td>
                        <td className="num">{px(s.entry)}</td><td className="num">{px(s.target)}</td><td className="num">{px(s.stop)}</td>
                        <td className="num">{s.rr?.toFixed(2)}</td><td><ProbBar p={s.probability} /></td>
                        <td className={clsx("num", pnlClass(s.net_expected))}>{inr(s.net_expected, true)}</td>
                        <td className="num text-xs">{time(s.valid_from)}–{time(s.valid_until)}</td>
                        <td><Badge tone={st.tone} dot={s.status === "entered"}>{st.label}</Badge></td>
                        <td className={clsx("num", pnlClass(s.net))}>{inr(s.net, true)}</td>
                      </tr>
                      {open === s.id && (
                        <tr><td colSpan={12} className="whitespace-normal bg-slate-900/[0.02] text-xs leading-relaxed text-slate-600 dark:bg-white/[0.02] dark:text-slate-300">
                          <b>Reason:</b> {s.reason}<br /><b>Entry rule:</b> qty {s.qty}; entry {time(s.entry_time)} @ {px(s.entry_price)} → exit {time(s.exit_time)} @ {px(s.exit_price)} · costs {inr(s.costs)} · confidence {s.confidence} · model {s.model_version}
                        </td></tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : <Empty icon={<CircleOff className="h-5 w-5" />} title="No suggestions for this day">Either the plan is not frozen yet (~09:22 IST) or no setup met the probability and profit thresholds.</Empty>}
      </Card>
    </>
  );
}
