import {
  CandlestickSeries, ColorType, createChart, createSeriesMarkers, CrosshairMode, LineStyle,
  type IChartApi, type SeriesMarker, type Time,
} from "lightweight-charts";
import { useEffect, useRef } from "react";
import { useTheme } from "../lib/state";

export interface PriceLine { price: number; color: string; title: string; dashed?: boolean; width?: 1 | 2 | 3 }

export default function CandleChart({ data, lines = [], markers = [], height = 420, intraday = false }: {
  data: { time: string | number; open: number; high: number; low: number; close: number }[];
  lines?: PriceLine[]; markers?: SeriesMarker<Time>[]; height?: number; intraday?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const { isDark } = useTheme();

  useEffect(() => {
    if (!ref.current) return;
    const text = isDark ? "#94a3b8" : "#475569";
    const grid = isDark ? "rgba(255,255,255,0.05)" : "rgba(15,23,42,0.06)";
    const chart: IChartApi = createChart(ref.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: text, fontFamily: "Inter Variable, sans-serif", attributionLogo: false },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: intraday, secondsVisible: false },
    });
    const s = chart.addSeries(CandlestickSeries, {
      upColor: "#10b981", downColor: "#f43f5e", borderVisible: false, wickUpColor: "#10b981", wickDownColor: "#f43f5e",
    });
    s.setData(data as any);
    lines.forEach((l) => s.createPriceLine({
      price: l.price, color: l.color, lineWidth: l.width ?? 1, lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid,
      axisLabelVisible: true, title: l.title,
    }));
    if (markers.length) createSeriesMarkers(s, markers);
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [data, lines, markers, isDark, intraday]);

  return <div ref={ref} style={{ height }} className="w-full" />;
}
