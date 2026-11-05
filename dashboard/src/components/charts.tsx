import type { ReactNode } from "react";
import { useTheme } from "../lib/state";

export function useChartColors() {
  const { isDark } = useTheme();
  return {
    grid: isDark ? "rgba(255,255,255,0.06)" : "rgba(15,23,42,0.07)",
    axis: isDark ? "#64748b" : "#94a3b8",
    text: isDark ? "#cbd5e1" : "#334155",
    profit: "#10b981",
    loss: "#f43f5e",
    violet: "#8b5cf6",
    cyan: "#22d3ee",
    amber: "#f59e0b",
    bg: isDark ? "#06080d" : "#ffffff",
  };
}

export const axisProps = (c: ReturnType<typeof useChartColors>) => ({
  stroke: c.axis, tick: { fill: c.axis, fontSize: 11 }, tickLine: false, axisLine: false,
});

export function ChartTip({ active, payload, label, render }: {
  active?: boolean; payload?: any[]; label?: any; render?: (p: any[], label: any) => ReactNode;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-xl border border-slate-200 bg-white/95 px-3 py-2 text-xs shadow-xl backdrop-blur dark:border-white/10 dark:bg-slate-900/95">
      {render ? render(payload, label) : (
        <>
          <div className="mb-1 font-medium text-slate-900 dark:text-white">{label}</div>
          {payload.map((p) => (
            <div key={p.dataKey} className="flex items-center gap-2 text-slate-600 dark:text-slate-300">
              <span className="h-2 w-2 rounded-full" style={{ background: p.color || p.fill }} />
              {p.name}: <span className="num">{typeof p.value === "number" ? p.value.toFixed(2) : p.value}</span>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
