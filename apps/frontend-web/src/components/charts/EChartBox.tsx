import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, CandlestickChart, LineChart } from "echarts/charts";
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsOption } from "echarts";
import { useTheme } from "@/app/theme";

echarts.use([
  BarChart,
  CandlestickChart,
  LineChart,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
  CanvasRenderer,
]);

export interface EChartPalette {
  ink1: string;
  ink3: string;
  inkMuted: string;
  grid: string;
  gold: string;
  blue: string;
  purple: string;
  emerald: string;
  rose: string;
  slate: string;
  surface: string;
}

/** Reads active CSS chart tokens so ECharts follows light/dark themes automatically. */
export function readEChartPalette(): EChartPalette {
  if (typeof window === "undefined") {
    return {
      ink1: "#12151C",
      ink3: "#5E6675",
      inkMuted: "#656E78",
      grid: "rgba(17, 24, 39, 0.07)",
      gold: "#C2820A",
      blue: "#2457D6",
      purple: "#6D48D6",
      emerald: "#11825F",
      rose: "#CC3340",
      slate: "#8A93A3",
      surface: "#FFFFFF",
    };
  }
  const styles = getComputedStyle(document.documentElement);
  const pick = (name: string, fallback: string) => styles.getPropertyValue(name).trim() || fallback;
  return {
    ink1: pick("--ink-1", "#12151C"),
    ink3: pick("--ink-3", "#5E6675"),
    inkMuted: pick("--ink-muted", "#656E78"),
    grid: pick("--chart-grid", "rgba(17, 24, 39, 0.07)"),
    gold: pick("--chart-gold", "#C2820A"),
    blue: pick("--chart-blue", "#2457D6"),
    purple: pick("--chart-purple", "#6D48D6"),
    emerald: pick("--chart-emerald", "#11825F"),
    rose: pick("--chart-rose", "#CC3340"),
    slate: pick("--chart-slate", "#8A93A3"),
    surface: pick("--bg-surface", "#FFFFFF"),
  };
}

/** Responsive Apache ECharts container synchronized with theme switches and ResizeObserver. */
export function EChartBox({
  option,
  height = 280,
  className = "",
}: {
  option: EChartsOption | ((palette: EChartPalette) => EChartsOption);
  height?: number;
  className?: string;
}) {
  const { theme } = useTheme();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const chart = echarts.init(el);
    instanceRef.current = chart;

    const resizeObserver = new ResizeObserver(() => {
      chart.resize();
    });
    resizeObserver.observe(el);

    return () => {
      resizeObserver.disconnect();
      chart.dispose();
      instanceRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = instanceRef.current;
    if (!chart) return;
    // ThemeProvider applies data-theme in its effect, after child effects run.
    const frame = requestAnimationFrame(() => {
      if (chart.isDisposed()) return;
      const resolved = typeof option === "function" ? option(readEChartPalette()) : option;
      chart.setOption(resolved, true);
    });
    return () => cancelAnimationFrame(frame);
  }, [option, theme]);

  return (
    <div
      ref={containerRef}
      className={`w-full min-w-0 ${className}`.trim()}
      style={{ height: `${height}px` }}
    />
  );
}
