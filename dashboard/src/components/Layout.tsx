import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  Activity, BarChart3, Bot, BrainCircuit, CandlestickChart, Gauge, LayoutDashboard, ListChecks, LogOut, Menu, Moon,
  ScrollText, ShieldCheck, Sun, Target, TriangleAlert, X,
} from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import { api, useApi } from "../lib/api";
import { useMode, useTheme } from "../lib/state";
import { Badge, Segmented } from "./ui";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/suggestions", label: "Today's suggestions", icon: Target },
  { to: "/charts", label: "Charts", icon: CandlestickChart },
  { to: "/trades", label: "Trade log", icon: ScrollText },
  { to: "/performance", label: "Performance", icon: BarChart3 },
  { to: "/accuracy", label: "Accuracy & calibration", icon: Gauge },
  { to: "/mistakes", label: "Mistake analysis", icon: TriangleAlert },
  { to: "/models", label: "Learning history", icon: BrainCircuit },
  { to: "/system", label: "System health", icon: Activity },
  { to: "/readiness", label: "Go-live readiness", icon: ListChecks },
];

const MARKET: Record<string, { label: string; tone: string; dot?: boolean }> = {
  open: { label: "Market open", tone: "emerald", dot: true },
  pre_open: { label: "Pre-open", tone: "amber" },
  closed: { label: "Market closed", tone: "zinc" },
  closed_holiday: { label: "Holiday / weekend", tone: "zinc" },
  replay: { label: "Replay data", tone: "violet" },
};

export default function Layout() {
  const [open, setOpen] = useState(false);
  const { mode, setMode } = useMode();
  const { isDark, toggle } = useTheme();
  const qc = useQueryClient();
  const nav = useNavigate();
  const ov = useApi<any>("/api/overview", { refetch: 60_000 });
  const ms = MARKET[ov.data?.market_status ?? "closed"] ?? MARKET.closed;

  const logout = async () => { await api("/api/auth/logout", { method: "POST" }); qc.clear(); nav("/login"); };

  const side = (
    <nav className="flex h-full flex-col gap-1 p-4">
      <div className="mb-6 flex items-center gap-3 px-2 pt-1">
        <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-violet-500 to-cyan-400 shadow-lg shadow-violet-500/30">
          <Bot className="h-5 w-5 text-white" />
        </div>
        <div>
          <div className="text-sm font-semibold tracking-tight text-slate-900 dark:text-white">Pivot<span className="gradient-text">·AI</span></div>
          <div className="text-[11px] text-slate-500">NSE paper trading</div>
        </div>
      </div>
      {NAV.map(({ to, label, icon: Icon }) => (
        <NavLink key={to} to={to} end={to === "/"} onClick={() => setOpen(false)}
          className={({ isActive }) => clsx(
            "group flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition",
            isActive ? "bg-gradient-to-r from-violet-500/15 to-cyan-400/5 font-medium text-slate-900 ring-1 ring-inset ring-violet-500/20 dark:text-white"
              : "text-slate-500 hover:bg-slate-900/[0.04] hover:text-slate-900 dark:text-slate-400 dark:hover:bg-white/[0.04] dark:hover:text-white")}>
          <Icon className="h-4 w-4 shrink-0 opacity-80" />{label}
        </NavLink>
      ))}
      <div className="mt-auto rounded-2xl border border-emerald-500/20 bg-emerald-500/5 p-3 text-xs text-emerald-700 dark:text-emerald-300">
        <div className="flex items-center gap-2 font-medium"><ShieldCheck className="h-4 w-4" />Paper trading only</div>
        <p className="mt-1 text-[11px] leading-relaxed opacity-80">No real orders can be placed. Live trading is hard-disabled.</p>
      </div>
    </nav>
  );

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 border-r border-slate-200/70 bg-white/40 backdrop-blur-xl lg:block dark:border-white/[0.06] dark:bg-black/20">{side}</aside>
      {open && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="absolute inset-0 bg-black/50 backdrop-blur-sm" onClick={() => setOpen(false)} />
          <aside className="absolute left-0 top-0 h-full w-72 bg-white dark:bg-[#0a0d14]">{side}</aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-40 flex items-center gap-3 border-b border-slate-200/70 bg-white/60 px-4 py-3 backdrop-blur-xl sm:px-6 dark:border-white/[0.06] dark:bg-[#06080d]/60">
          <button className="btn-ghost lg:hidden" onClick={() => setOpen(!open)}>{open ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}</button>
          <Badge tone={ms.tone} dot={ms.dot}>{ms.label}</Badge>
          {ov.data?.model && (
            <span className="hidden text-xs text-slate-500 md:inline">model <span className="num text-slate-700 dark:text-slate-300">{ov.data.model.version}</span></span>
          )}
          <div className="ml-auto flex items-center gap-2">
            <Segmented value={mode} onChange={setMode} options={[{ value: "live", label: "Live" }, { value: "replay", label: "Replay" }]} />
            <button className="btn-ghost" onClick={toggle} title="Toggle theme">{isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}</button>
            <button className="btn-ghost" onClick={logout} title="Log out"><LogOut className="h-4 w-4" /></button>
          </div>
        </header>
        {mode === "replay" && (
          <div className="border-b border-violet-500/20 bg-violet-500/10 px-6 py-2 text-xs text-violet-700 dark:text-violet-300">
            Showing <b>replay</b> results (the full daily loop simulated on past days). Switch to <b>Live</b> for real forward paper trading.
          </div>
        )}
        <main className="mx-auto w-full max-w-[1500px] flex-1 px-4 py-6 sm:px-6 lg:px-8"><Outlet /></main>
        <footer className="px-8 pb-6 text-center text-[11px] text-slate-400">
          Probabilities are model estimates, not guarantees. Paper results do not prove future profits.
        </footer>
      </div>
    </div>
  );
}
