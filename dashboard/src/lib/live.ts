import { useEffect, useRef, useState } from "react";

export interface LiveQuote { sequence: number; exchange_ts: number; received_ts: number; price: number; }
export interface LiveState { connected: boolean; quotes: Record<string, LiveQuote>; stream: boolean; }

/** Live LTP via /ws/quotes (falls back gracefully when the feed is off-market). */
export function useLiveQuotes(): LiveState {
  const [state, setState] = useState<LiveState>({ connected: false, quotes: {}, stream: false });
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let stopped = false, retry: ReturnType<typeof setTimeout> | null = null;
    const open = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws/quotes`);
      wsRef.current = ws;
      ws.onmessage = (e) => {
        try {
          const d = JSON.parse(e.data);
          setState({ connected: !!d.connected, quotes: d.quotes ?? {}, stream: true });
        } catch { /* ignore */ }
      };
      ws.onclose = () => {
        setState((s) => ({ ...s, stream: false, connected: false }));
        if (!stopped) retry = setTimeout(open, 3000);
      };
      ws.onerror = () => ws.close();
    };
    open();
    return () => { stopped = true; if (retry) clearTimeout(retry); wsRef.current?.close(); };
  }, []);

  return state;
}
