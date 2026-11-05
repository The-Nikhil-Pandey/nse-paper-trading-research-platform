import clsx from "clsx";
import { Info, Loader2 } from "lucide-react";
import type { ReactNode } from "react";

export function Card({ children, className, title, hint, action }: {
  children: ReactNode; className?: string; title?: ReactNode; hint?: string; action?: ReactNode;
}) {
  return (
    <section className={clsx("glass p-5", className)}>
      {(title || action) && (
        <div className="mb-4 flex items-center justify-between gap-3">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-white">
            {title}{hint && <Tip text={hint} />}
          </h3>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function Tip({ text }: { text: string }) {
  return (
    <span className="group relative inline-flex">
      <Info className="h-3.5 w-3.5 cursor-help text-slate-400 transition group-hover:text-violet-400" />
      <span className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 w-64 -translate-x-1/2 rounded-xl border border-slate-200 bg-white p-3 text-xs font-normal normal-case leading-relaxed tracking-normal text-slate-600 opacity-0 shadow-xl transition group-hover:opacity-100 dark:border-white/10 dark:bg-slate-900 dark:text-slate-300">
        {text}
      </span>
    </span>
  );
}

export function Stat({ label, value, sub, hint, tone, icon }: {
  label: string; value: ReactNode; sub?: ReactNode; hint?: string; tone?: string; icon?: ReactNode;
}) {
  return (
    <div className="glass group relative overflow-hidden p-5">
      <div className="pointer-events-none absolute -right-10 -top-10 h-32 w-32 rounded-full bg-gradient-to-br from-violet-500/10 to-cyan-400/10 blur-2xl transition group-hover:from-violet-500/20" />
      <div className="flex items-center justify-between">
        <span className="label flex items-center gap-1.5">{label}{hint && <Tip text={hint} />}</span>
        {icon && <span className="text-slate-400">{icon}</span>}
      </div>
      <div className={clsx("num mt-3 text-2xl font-semibold text-slate-900 dark:text-white", tone)}>{value}</div>
      {sub && <div className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{sub}</div>}
    </div>
  );
}

const TONES: Record<string, string> = {
  slate: "bg-slate-500/10 text-slate-600 ring-slate-500/20 dark:text-slate-300",
  violet: "bg-violet-500/10 text-violet-600 ring-violet-500/25 dark:text-violet-300",
  emerald: "bg-emerald-500/10 text-emerald-600 ring-emerald-500/25 dark:text-emerald-300",
  rose: "bg-rose-500/10 text-rose-600 ring-rose-500/25 dark:text-rose-300",
  amber: "bg-amber-500/10 text-amber-700 ring-amber-500/25 dark:text-amber-300",
  cyan: "bg-cyan-500/10 text-cyan-700 ring-cyan-500/25 dark:text-cyan-300",
  zinc: "bg-zinc-500/10 text-zinc-500 ring-zinc-500/20 dark:text-zinc-400",
};

export function Badge({ children, tone = "slate", dot, className }: {
  children: ReactNode; tone?: string; dot?: boolean; className?: string;
}) {
  return (
    <span className={clsx("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset", TONES[tone], className)}>
      {dot && <span className="h-1.5 w-1.5 animate-pulse-soft rounded-full bg-current" />}
      {children}
    </span>
  );
}

export function Loading({ h = "h-40" }: { h?: string }) {
  return (
    <div className={clsx("glass flex items-center justify-center", h)}>
      <Loader2 className="h-5 w-5 animate-spin text-violet-400" />
    </div>
  );
}

export function Empty({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-10 text-center">
      {icon && <div className="mb-1 rounded-2xl bg-violet-500/10 p-3 text-violet-400">{icon}</div>}
      <div className="text-sm font-medium text-slate-700 dark:text-slate-200">{title}</div>
      {children && <div className="max-w-md text-xs leading-relaxed text-slate-500 dark:text-slate-400">{children}</div>}
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  return (
    <div className="glass border-rose-500/30 p-4 text-sm text-rose-500">
      {(error as Error)?.message ?? "Something went wrong"}
    </div>
  );
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle?: string; children?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{subtitle}</p>}
      </div>
      {children}
    </div>
  );
}

export function Segmented<T extends string>({ value, onChange, options }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[];
}) {
  return (
    <div className="inline-flex rounded-xl border border-slate-200 bg-white/60 p-1 dark:border-white/10 dark:bg-white/[0.03]">
      {options.map((o) => (
        <button key={o.value} onClick={() => onChange(o.value)}
          className={clsx("rounded-lg px-3 py-1.5 text-xs font-medium transition",
            value === o.value ? "bg-slate-900 text-white shadow dark:bg-white dark:text-slate-900"
              : "text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function ProbBar({ p, threshold = 0.7 }: { p?: number | null; threshold?: number }) {
  const v = Math.max(0, Math.min(1, p ?? 0));
  return (
    <div className="flex items-center gap-2">
      <div className="relative h-1.5 w-24 overflow-hidden rounded-full bg-slate-200 dark:bg-white/10">
        <div className={clsx("h-full rounded-full", v >= threshold ? "bg-gradient-to-r from-emerald-500 to-cyan-400" : "bg-gradient-to-r from-violet-500 to-fuchsia-400")}
          style={{ width: `${v * 100}%` }} />
        <div className="absolute top-0 h-full w-px bg-slate-900/40 dark:bg-white/50" style={{ left: `${threshold * 100}%` }} />
      </div>
      <span className="num text-xs">{p == null ? "—" : `${Math.round(v * 100)}%`}</span>
    </div>
  );
}
