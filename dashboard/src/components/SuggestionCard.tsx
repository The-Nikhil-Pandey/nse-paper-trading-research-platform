import clsx from "clsx";
import { ArrowDownRight, ArrowUpRight, ChevronDown, Clock } from "lucide-react";
import { useState } from "react";
import { inr, pnlClass, px, setupName, STATUS, time } from "../lib/format";
import { Badge, ProbBar, Tip } from "./ui";

export default function SuggestionCard({ s, threshold = 0.7 }: { s: any; threshold?: number }) {
  const [open, setOpen] = useState(false);
  const buy = s.side === "buy";
  const st = STATUS[s.status] ?? STATUS.waiting;
  return (
    <div className="glass relative overflow-hidden p-5">
      <div className={clsx("absolute inset-y-0 left-0 w-1", buy ? "bg-gradient-to-b from-emerald-400 to-cyan-400" : "bg-gradient-to-b from-rose-400 to-fuchsia-500")} />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className={clsx("grid h-10 w-10 place-items-center rounded-xl", buy ? "bg-emerald-500/10 text-emerald-500" : "bg-rose-500/10 text-rose-500")}>
            {buy ? <ArrowUpRight className="h-5 w-5" /> : <ArrowDownRight className="h-5 w-5" />}
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-base font-semibold text-slate-900 dark:text-white">{s.symbol}</span>
              <Badge tone={buy ? "emerald" : "rose"}>{buy ? "BUY" : "SELL"}</Badge>
              <Badge tone="cyan">{s.pivot_method}</Badge>
            </div>
            <div className="mt-0.5 text-xs text-slate-500">{setupName(s.setup)}</div>
          </div>
        </div>
        <Badge tone={st.tone} dot={s.status === "entered"}>{st.label}</Badge>
      </div>

      <div className="mt-5 grid grid-cols-3 gap-3 sm:grid-cols-6">
        {[["Entry", px(s.entry)], ["Target", px(s.target)], ["Stop", px(s.stop)], ["R:R", s.rr?.toFixed(2)],
          ["Qty", s.qty], ["Net EV", <span className={pnlClass(s.net_expected)}>{inr(s.net_expected, true)}</span>]].map(([k, v], i) => (
          <div key={i}>
            <div className="label">{k}</div>
            <div className="num mt-1 text-sm font-medium text-slate-900 dark:text-white">{v}</div>
          </div>
        ))}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-slate-500">
        <span className="flex items-center gap-2">{s.probability_basis === "assumed_heuristic" ? "Assumed p (not learned)" : "Model probability"} <ProbBar p={s.probability} threshold={threshold} />
          <Tip text={s.probability_basis === "assumed_heuristic" ? "Rule-based scalp uses an unvalidated 55% assumption for EV screening; this is not calibrated confidence." : `Calibrated chance the target is hit before the stop. Confidence: ${s.confidence}. Minimum over the valid window.`} /></span>
        <span className="flex items-center gap-1.5"><Clock className="h-3.5 w-3.5" />valid {time(s.valid_from)}–{time(s.valid_until)} IST</span>
        {s.net != null && <span>Realized <b className={clsx("num", pnlClass(s.net))}>{inr(s.net, true)}</b> (costs {inr(s.costs)})</span>}
      </div>

      <button onClick={() => setOpen(!open)} className="mt-3 flex items-center gap-1 text-xs font-medium text-violet-500 hover:text-violet-400">
        Why this trade? <ChevronDown className={clsx("h-3.5 w-3.5 transition", open && "rotate-180")} />
      </button>
      {open && <p className="mt-2 rounded-xl bg-slate-900/[0.03] p-3 text-xs leading-relaxed text-slate-600 dark:bg-white/[0.03] dark:text-slate-300">{s.reason}</p>}
    </div>
  );
}
