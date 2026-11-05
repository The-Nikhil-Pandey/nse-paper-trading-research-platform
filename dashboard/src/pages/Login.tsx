import { Bot, Loader2, Lock } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { api } from "../lib/api";

export default function Login() {
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const nav = useNavigate();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      await api("/api/auth/login", { method: "POST", body: JSON.stringify({ username: u, password: p }) });
      nav("/");
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="relative grid min-h-screen place-items-center overflow-hidden px-4">
      <div className="pointer-events-none absolute left-1/2 top-1/3 h-[480px] w-[480px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-gradient-to-tr from-violet-600/30 via-fuchsia-500/20 to-cyan-400/20 blur-3xl" />
      <form onSubmit={submit} className="glass relative w-full max-w-sm p-8">
        <div className="mb-8 flex flex-col items-center text-center">
          <div className="mb-4 grid h-12 w-12 place-items-center rounded-2xl bg-gradient-to-br from-violet-500 to-cyan-400 shadow-xl shadow-violet-500/30">
            <Bot className="h-6 w-6 text-white" />
          </div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900 dark:text-white">Pivot<span className="gradient-text">·AI</span></h1>
          <p className="mt-1 text-sm text-slate-500">NSE paper trading terminal</p>
        </div>
        <label className="label">Username</label>
        <input className="input mb-4 mt-1.5" value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" autoFocus />
        <label className="label">Password</label>
        <input className="input mt-1.5" type="password" value={p} onChange={(e) => setP(e.target.value)} autoComplete="current-password" />
        {err && <div className="mt-4 rounded-xl bg-rose-500/10 px-3 py-2 text-xs text-rose-500">{err}</div>}
        <button className="btn mt-6 w-full justify-center" disabled={busy || !u || !p}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Lock className="h-4 w-4" />} Sign in
        </button>
        <p className="mt-6 text-center text-[11px] text-slate-400">Paper trading only · no real orders</p>
      </form>
    </div>
  );
}
