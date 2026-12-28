import { Activity } from "lucide-react";
import { useLiveFeed } from "../lib/live";
import { inr, px, pnlClass } from "../lib/format";
import { Card } from "./ui";

/** Open paper positions marked-to-market every second from the websocket LTP feed.
 *  MTM shown is unrealized gross before remaining exit costs. */
export default function LivePositions({ trades }: { trades: any[] }) {
  const { quotes, connected } = useLiveFeed();
  const open = (trades ?? []).filter((t) => t.status === "entered" || t.status === "waiting");
  if (!open.length) return null;

  const rows = open.map((t) => {
    const ltp = quotes[t.symbol]?.price;
    const dir = t.side === "buy" ? 1 : -1;
    const mtm = ltp != null && t.entry_price != null ? dir * (ltp - t.entry_price) * (t.qty ?? 0) : null;
    const tgtDist = ltp != null && t.target ? (t.target - ltp) / ltp * 100 * dir : null;
    const stpDist = ltp != null && t.stop ? (ltp - t.stop) / ltp * 100 * dir : null;
    return { t, ltp, mtm, tgtDist, stpDist };
  });
  const total = rows.reduce((s, r) => s + (r.mtm ?? 0), 0);
  const anyMtm = rows.some((r) => r.mtm != null);

  return (
    <Card title={<span className="flex items-center gap-2"><Activity className="h-4 w-4 text-emerald-500" />Live positions
      <span className={`num text-sm font-semibold ${anyMtm ? pnlClass(total) : "text-slate-400"}`}>{anyMtm ? inr(total, true) : "—"}</span></span>}
      hint={connected ? "Mark-to-market from live ticks, before remaining exit costs." : "Live feed offline — last known prices."}>
      <div className="overflow-x-auto">
        <table className="table-x">
          <thead><tr><th>Symbol</th><th>Side</th><th>Status</th><th>Entry</th><th>LTP</th><th>To target</th><th>To stop</th><th>MTM</th></tr></thead>
          <tbody>
            {rows.map(({ t, ltp, mtm, tgtDist, stpDist }) => (
              <tr key={t.id}>
                <td className="font-medium">{t.symbol}</td>
                <td className={t.side === "buy" ? "text-emerald-500" : "text-rose-500"}>{t.side.toUpperCase()}</td>
                <td className="text-slate-500">{t.status === "entered" ? "Open" : "Waiting"}</td>
                <td className="num">{t.entry_price != null ? px(t.entry_price) : px(t.entry)}</td>
                <td className="num">{ltp != null ? px(ltp) : "—"}</td>
                <td className="num text-emerald-500">{tgtDist != null ? `${tgtDist.toFixed(2)}%` : "—"}</td>
                <td className="num text-rose-500">{stpDist != null ? `${stpDist.toFixed(2)}%` : "—"}</td>
                <td className={`num font-medium ${mtm != null ? pnlClass(mtm) : ""}`}>{mtm != null ? inr(mtm, true) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
