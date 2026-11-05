const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const pxFmt = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const inr = (v?: number | null, sign = false) =>
  v == null ? "—" : `${sign && v > 0 ? "+" : v < 0 ? "−" : ""}₹${inrFmt.format(Math.abs(v))}`;
export const px = (v?: number | null) => (v == null ? "—" : pxFmt.format(v));
export const pct = (v?: number | null, d = 0) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
export const num = (v?: number | null, d = 2) => (v == null ? "—" : v.toFixed(d));
export const pnlClass = (v?: number | null) =>
  v == null ? "" : v > 0 ? "text-emerald-500 dark:text-emerald-400" : v < 0 ? "text-rose-500 dark:text-rose-400" : "";
export const time = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata", hour12: false }) : "—";
export const dateFmt = (iso?: string | null) =>
  iso ? new Date(iso + (iso.length === 10 ? "T00:00:00" : "")).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—";
export const setupName = (s?: string) => {
  if (!s) return "—";
  const [base, t, st] = s.split("|");
  const nice: Record<string, string> = {
    s1_bounce: "S1 bounce", s2_bounce: "S2 bounce", r1_reject: "R1 rejection", r2_reject: "R2 rejection",
    r1_breakout: "R1 breakout", s1_breakdown: "S1 breakdown",
  };
  return `${nice[base] ?? base}${t ? ` → ${t.replace("T=", "")}` : ""}${st ? ` · ${st.replace("S=", "")} ATR stop` : ""}`;
};
export const STATUS: Record<string, { label: string; tone: string }> = {
  waiting: { label: "Waiting", tone: "slate" },
  entered: { label: "Entered", tone: "violet" },
  target_hit: { label: "Target hit", tone: "emerald" },
  stop_hit: { label: "Stop hit", tone: "rose" },
  time_exit: { label: "Time exit", tone: "amber" },
  expired: { label: "Expired", tone: "zinc" },
  cancelled: { label: "Cancelled", tone: "zinc" },
};
