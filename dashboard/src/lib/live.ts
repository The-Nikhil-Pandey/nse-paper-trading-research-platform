import { useEffect, useRef, useState } from "react";

export interface LiveQuote { sequence: number; exchange_ts: number; received_ts: number; price: number; }
export interface TickBucket { ts: number; o: number; h: number; l: number; c: number; n: number; }
export interface LiveState { connected: boolean; quotes: Record<string, LiveQuote>; stream: boolean; }
export interface LiveFeed extends LiveState { bars: Record<string, TickBucket[]>; }

function useWs(path: string, map: (d: any) => Omit<LiveFeed, "stream">): LiveFeed {
  const [state, setState] = useState<LiveFeed>({ connected: false, quotes: {}, bars: {}, stream: false });
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let stopped = false, retry: ReturnType<typeof setTimeout> | null = null;
    const open = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}${path}`);
      wsRef.current = ws;
      ws.onmessage = (e) => {
        try { setState({ ...map(JSON.parse(e.data)), stream: true }); } catch { /* ignore */ }
      };
      ws.onclose = () => {
        setState((s) => ({ ...s, stream: false, connected: false }));
        if (!stopped) retry = setTimeout(open, 3000);
      };
      ws.onerror = () => ws.close();
    };
    open();
    return () => { stopped = true; if (retry) clearTimeout(retry); wsRef.current?.close(); };
  }, [path]);

  return state;
}

/** Live LTP via /ws/quotes (falls back gracefully when the feed is off-market). */
export function useLiveQuotes(): LiveState {
  return useWs("/ws/quotes", (d) => ({ connected: !!d.connected, quotes: d.quotes ?? {}, bars: {} }));
}

/** Live LTP + 1-minute tick candles via /ws/live. */
export function useLiveFeed(): LiveFeed {
  return useWs("/ws/live", (d) => ({
    connected: !!d.connected, quotes: d.quotes ?? {}, bars: d.bars ?? {},
  }));
}
