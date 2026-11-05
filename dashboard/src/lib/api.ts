import { useQuery } from "@tanstack/react-query";
import { useMode } from "./state";

export class AuthError extends Error {}

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...init });
  if (r.status === 401) throw new AuthError("login required");
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail ?? msg; } catch { /* ignore */ }
    throw new Error(msg);
  }
  return r.json();
}

/** Query a run-mode aware endpoint: appends ?run_mode=live|replay. */
export function useApi<T = any>(path: string, opts: { refetch?: number; enabled?: boolean; modeAware?: boolean } = {}) {
  const { mode } = useMode();
  const aware = opts.modeAware ?? true;
  const sep = path.includes("?") ? "&" : "?";
  const url = aware ? `${path}${sep}run_mode=${mode}` : path;
  return useQuery<T>({
    queryKey: [url],
    queryFn: () => api<T>(url),
    refetchInterval: opts.refetch,
    enabled: opts.enabled ?? true,
    retry: (n, e) => !(e instanceof AuthError) && n < 2,
  });
}

export function modeUrl(path: string, mode: string) {
  return `${path}${path.includes("?") ? "&" : "?"}run_mode=${mode}`;
}
