import clsx from "clsx";
import { useEffect, useRef, useState } from "react";
import { useLiveQuotes } from "../lib/live";
import { px } from "../lib/format";

/** Scrolling strip of live LTPs; flashes green/red on tick direction. */
export default function LiveTape() {
  const { connected, quotes, stream } = useLiveQuotes();
  const [dir, setDir] = useState<Record<string, 1 | -1>>({});
  const prev = useRef<Record<string, number>>({});

  useEffect(() => {
    const next: Record<string, 1 | -1> = {};
    for (const [s, q] of Object.entries(quotes)) {
      const p = prev.current[s];
      if (p !== undefined && q.price !== p) next[s] = q.price > p ? 1 : -1;
      prev.current[s] = q.price;
    }
    if (Object.keys(next).length) {
      setDir(next);
      const t = setTimeout(() => setDir({}), 800);
      return () => clearTimeout(t);
    }
  }, [quotes]);

  const items = Object.entries(quotes).sort(([a], [b]) => a.localeCompare(b));
  if (!stream || !items.length) return null;

  return (
    <div className="flex max-w-[45vw] items-center gap-3 overflow-x-auto text-xs scrollbar-none" title={connected ? "Live tick feed" : "Feed offline"}>
      <span className={clsx("h-1.5 w-1.5 shrink-0 rounded-full", connected ? "bg-emerald-500 animate-pulse" : "bg-zinc-400")} />
      {items.map(([s, q]) => (
        <span key={s} className="flex shrink-0 items-baseline gap-1">
          <span className="text-slate-500">{s}</span>
          <span className={clsx("num font-medium", dir[s] === 1 ? "text-emerald-500" : dir[s] === -1 ? "text-rose-500" : "text-slate-700 dark:text-slate-200")}>
            {px(q.price)}
          </span>
        </span>
      ))}
    </div>
  );
}
