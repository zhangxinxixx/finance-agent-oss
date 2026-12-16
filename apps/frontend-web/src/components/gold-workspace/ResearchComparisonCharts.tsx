import { lazy, Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchMacroHistory } from "@/adapters/macroDetail";
import type { MarketMonitorHistoryPoint, MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import { buildCrossAssetSeries } from "@/components/market-monitor/crossAssetModel";
import { researchDate, researchTime } from "./goldPresentation";

const Chart = lazy(() => import("@/components/charts/EChartBox").then(module => ({ default: module.EChartBox })));
export type PricePoint = Pick<MarketMonitorHistoryPoint, "date" | "XAUUSD" | "DXY">;

function observationRows(history: MarketMonitorHistoryResponse) {
  const rows = history.series.map(r => ({ ...r })).sort((a,b) => a.date.localeCompare(b.date));
  // Newer history responses carry explicit point eligibility. Reuse the market reader's checks.
  for (const key of ["XAUUSD","DXY"] as const) {
    if (!history.series_metadata?.[key]) continue;
    const accepted = new Map(buildCrossAssetSeries(history,key).points.map(p => [p.date,p.raw]));
    for (const row of rows) {
      row[key] = accepted.get(row.date) ?? null;
      if (key === "XAUUSD" && row.XAUUSD === null) row.xauusd_ohlc = null;
    }
  }
  return rows;
}

export function useObservationHistory() {
  const query = useQuery({
    queryKey: ["market-monitor-history", "1M", 30],
    queryFn: ({ signal }) => fetchMacroHistory(signal), staleTime: 60_000, retry: false,
  });
  const h = query.data;
  const dates = h?.series.map(row => row.date) ?? [];
  const invalid = h && (h.timeframe !== "1M" || h.source_timeframe !== "1d" || Boolean(h.normalization_errors?.length)
    || dates.some(date => !researchDate(date)) || new Set(dates).size !== dates.length);
  const notice = query.error ? <p className="analysis-note" role="alert">日频观测读取失败。{query.error.message} <button type="button" className="gold-text-button" onClick={() => void query.refetch()}>重新读取</button></p> :
    invalid ? <p className="analysis-note">日频窗口或观察日期无法核对。</p> :
    !h ? <p role="status" className="analysis-caption">正在读取日频观测…</p> : null;
  return { history: h, rows: !notice && h ? observationRows(h) : [], notice };
}

type Line = { name: string; values: (number | null)[]; color: "gold" | "blue" | "purple"; pointsOnly?: boolean };

/** All series in one panel use the same displayed unit. Nulls stay as gaps. */
export function ReadingLineChart({ dates, lines, label, unit, height = 196, daily = false }: {
  dates: string[]; lines: Line[]; label: string; unit: string; height?: number; daily?: boolean;
}) {
  if (!lines.some(line => line.values.some(v => v !== null))) return <p className="reading-chart-empty">当前窗口缺少可绘制的观测值。</p>;
  // In a daily plot, keep a break across dates omitted from the response as well as explicit nulls.
  const slots = dates.flatMap((date, i) => {
    if (daily && i > 0 && Date.parse(date) - Date.parse(dates[i-1]) > 86_400_000) {
      return [{date: new Date(Date.parse(dates[i-1]) + 86_400_000).toISOString().slice(0,10), i: -1}, {date,i}];
    }
    return [{date,i}];
  });
  return <figure className="reading-line-chart" aria-label={label}>
    <figcaption>{lines.map(line => <span key={line.name}><i style={{ background: `var(--chart-${line.color})` }} />{line.name}</span>)}<small>{unit}</small></figcaption>
    <Suspense fallback={<p role="status">正在载入图表…</p>}><Chart height={height} option={p => ({
      animation: false, grid: { left: 48, right: 16, top: 12, bottom: 26 },
      tooltip: { trigger: "axis", renderMode: "richText", confine: true },
      xAxis: { type: "category", boundaryGap: false, data: slots.map(s => s.date), axisLabel: { formatter: (s: string) => s.slice(5), color: p.ink3, hideOverlap: true }, axisTick: { show: false }, axisLine: { lineStyle: { color: p.grid } } },
      yAxis: { type: "value", scale: true, splitNumber: 3, axisLabel: { color: p.ink3 }, splitLine: { lineStyle: { color: p.grid } } },
      series: lines.map(line => ({ type: "line", name: line.name, data: slots.map(s => s.i === -1 ? null : line.values[s.i]), connectNulls: false,
        symbol: "circle", showSymbol: true, symbolSize: dates.length < 4 ? 5 : 3,
        itemStyle: { color: p[line.color] }, lineStyle: { width: line.pointsOnly ? 0 : 2, color: p[line.color] },
        areaStyle: lines.length === 1 && !line.pointsOnly ? { opacity: 0.09, color: p[line.color] } : undefined })),
    })} /></Suspense>
  </figure>;
}

export function IndexedPrices({ rows, history }: { rows: PricePoint[]; history?: MarketMonitorHistoryResponse }) {
  const paired = (row: PricePoint) => row.XAUUSD != null && row.DXY != null;
  const first = rows.findIndex(paired);
  if (first === -1) return <p className="reading-chart-empty">此窗口没有同时提供黄金和美元原值的基准日。</p>;
  const window = rows.slice(first);
  const base = window[0];
  if (!base.XAUUSD || !base.DXY) return <p className="reading-chart-empty">共同起点读数为零，无法换算基期指数。</p>;
  return <><ReadingLineChart label="黄金与美元共同观察日走势" dates={window.map(r => r.date)} unit="基期 100" daily={Boolean(history)}
    lines={([["XAUUSD", "黄金", "gold"], ["DXY", "美元指数", "purple"]] as const).map(([key, name, color]) => ({
      name, color, pointsOnly: history?.series_metadata?.[key]?.line_eligible === false,
      values: window.map(row => !paired(row) ? null : Number((row[key]! / base[key]! * 100).toFixed(4))),
    }))} /><p className="analysis-caption">以 {base.date} 两项各自的原值为 100。空档保留缺值。</p></>;
}

export function WeeklyObservationPrices({ start, end }: { start: string; end: string }) {
  const { rows, history, notice } = useObservationHistory();
  return <>{history && <small className="analysis-caption">独立日线回看 · {start} 至 {end} · 读取于 {researchTime(history.generated_at)}</small>}
    {notice ?? <IndexedPrices rows={rows.filter(r => r.date >= start && r.date <= end)} history={history} />}</>;
}
