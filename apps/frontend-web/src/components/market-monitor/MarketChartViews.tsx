import { lazy, Suspense, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useDailyMarketHistory } from "@/hooks/useDailyMarketHistory";
import type { EChartsOption } from "echarts";
import { ArrowUpRight, RefreshCw } from "lucide-react";
import type { EChartPalette } from "@/components/charts/EChartBox";
import type { MarketMonitorHistoryPoint, MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import { StateNotice } from "@/components/ui/primitives";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { CrossAssetQuotes } from "./CrossAssetDrivers";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { CrossAssetPanel } from "./CrossAssetPanel";

const EChartBox = lazy(() =>
  import("@/components/charts/EChartBox").then((module) => ({ default: module.EChartBox })),
);

function fmtNum(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "暂缺";
  return value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

const plots = [
  ["candlestick", "黄金日 K"], ["close", "黄金收盘"], ["rates", "10Y 利率"], ["dxy", "美元指数"], ["gld", "GLD 持金"],
] as const;
type Plot = (typeof plots)[number][0];

const chartSeries = {
  candlestick: ["xauusd_ohlc"], close: ["XAUUSD"], rates: ["US10Y", "REAL10Y", "REAL_10Y", "T10YIE"],
  dxy: ["DXY"], gld: ["GLD_HOLDINGS"],
} as const;

function canConnect(meta?: NonNullable<MarketMonitorHistoryResponse["series_metadata"]>[string]) {
  return meta?.line_eligible && meta.expected_calendar_known && meta.calendar_status === "available";
}

export function historyOptions(
  series: MarketMonitorHistoryPoint[], metadata: MarketMonitorHistoryResponse["series_metadata"],
  plot: Plot, palette: EChartPalette,
): EChartsOption {
  const common: EChartsOption = {
    animation: false,
    tooltip: { trigger: "axis", confine: true },
    grid: { left: 48, right: 12, top: plot === "rates" ? 32 : 12, bottom: 24 },
    xAxis: {
      type: "category", data: series.map(pt => pt.date.slice(5)),
      axisLine: { lineStyle: { color: palette.grid } },
      axisLabel: { color: palette.inkMuted, fontSize: 11, hideOverlap: true },
    },
    yAxis: {
      type: "value", scale: true, splitNumber: 4,
      axisLabel: { color: palette.inkMuted, fontSize: 11, formatter: plot === "rates" ? "{value}%" : "{value}" },
      splitLine: { lineStyle: { color: palette.grid } },
    },
  };
  if (plot === "candlestick") {
    return {
      ...common,
      tooltip: {
        trigger: "axis", confine: true, renderMode: "richText",
        formatter: params => {
          const { dataIndex } = Array.isArray(params) ? params[0] : params;
          const row = series[dataIndex];
          if (!row) return "";
          const bar = row.xauusd_ohlc;
          if (!bar) return row.date + " UTC · 日K 缺失";
          return [row.date + " UTC · USD/oz", `开盘  ${fmtNum(bar.open)}`, `最高  ${fmtNum(bar.high)}`,
            `最低  ${fmtNum(bar.low)}`, `收盘  ${fmtNum(bar.close)}`].join("\n");
        },
      },
      series: [{
        name: "XAUUSD UTC 日K", type: "candlestick",
        data: series.map(({ xauusd_ohlc: bar }) => bar
          ? [bar.open, bar.close, bar.low, bar.high] : [null, null, null, null]),
        itemStyle: { color: palette.emerald, color0: palette.rose, borderColor: palette.emerald, borderColor0: palette.rose },
      }],
    };
  }

  const lines = {
    XAUUSD: ["黄金收盘 (USD/oz)", palette.gold], DXY: ["美元指数 (点)", palette.blue],
    GLD_HOLDINGS: ["GLD 持金量 (吨)", palette.emerald], US10Y: ["10Y 名义", palette.blue],
    REAL10Y: ["实际 REAL10Y", palette.emerald], REAL_10Y: ["实际 REAL_10Y", palette.gold], T10YIE: ["通胀补偿", palette.purple],
  };
  return {
    ...common,
    legend: { show: plot === "rates", top: 0, left: 0, type: "scroll", itemWidth: 12, itemHeight: 8,
      textStyle: { color: palette.ink3, fontSize: 12 } },
    series: chartSeries[plot].filter(key => series.some(pt => pt[key] != null)).map(key => {
      const [name, color] = lines[key];
      const connect = canConnect(metadata?.[key]);
      return {
        name, type: "line", data: series.map(pt => pt[key] ?? null), connectNulls: false,
        showAllSymbol: true, symbol: "circle", symbolSize: connect ? 4 : 6,
        lineStyle: { width: connect ? 2 : 0, color }, itemStyle: { color },
      };
    }),
  };
}

const units = {
  candlestick: "XAUUSD · UTC 日线 · USD/oz", close: "XAUUSD · UTC 收盘 · USD/oz",
  dxy: "美元指数 · 点", rates: "10 年期美债 · %", gld: "GLD 持金量 · 吨",
};

type Refresh = { onRefresh?: () => void; refreshing?: boolean };

function AssetHistory({ plot, onRefresh, refreshing }: { plot: Plot } & Refresh) {
  const history = useDailyMarketHistory("1M");
  const refresh = () => { onRefresh?.(); void history.refetch(); };
  if (history.issue) return <StateNotice kind="error" title={history.issue} onRetry={refresh} />;
  if (!history.data) return <p role="status">正在读取近一个月的观测…</p>;
  const { series, series_metadata: metadata } = history.data;
  const fields = chartSeries[plot];
  const samples = series.filter(pt => fields.some(key => pt[key] != null));
  if (!fields.some(key => samples.filter(pt => pt[key] != null).length >= 2)) {
    return <StateNotice kind="empty" title={`${units[plot]} 近一个月可比观测不足。`} onRetry={refresh} />;
  }
  const latest = samples[samples.length - 1];
  const bar = plot === "candlestick" ? latest.xauusd_ohlc : null;
  const singlePoints = plot !== "candlestick" && fields.some(key => series.some(pt => pt[key] != null) && !canConnect(metadata?.[key]));
  return <>
    <div className="cross-asset-heading">
      <h3 className="fa-section-title">{units[plot]}</h3>
      <div className="cross-asset-controls">
        <span className="fa-muted-text">近一月观测 · {samples[0].date} 至 {latest.date}</span>
        <button type="button" disabled={history.isFetching || refreshing} onClick={refresh}>刷新行情</button>
      </div>
    </div>
    {bar && <dl className="market-daily-prices" aria-label={latest.date + " UTC 黄金现货日线"}>
      <div><dt>日线日期</dt><dd>{latest.date} UTC</dd></div>
      {([["开盘", bar.open], ["最高", bar.high], ["最低", bar.low], ["收盘", bar.close]] as const).map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{fmtNum(value)}</dd></div>)}
    </dl>}
    <Suspense fallback={<div style={{ height: 280 }} aria-busy="true" />}>
      <EChartBox option={palette => historyOptions(series, metadata, plot, palette)} />
    </Suspense>
    {singlePoints && <p className="fa-muted-text">交易日历或连续性未确认的序列只标观测点，缺失日期不补值。</p>}
    {history.data.degraded && <p role="status">{history.data.message || "历史数据部分可用"}</p>}
  </>;
}

export function MarketChartViews({ children, policy, observations, workspace, phase, ...refresh }: {
  children: ReactNode; policy?: ReactNode; observations: MarketMonitorMetric[]; workspace?: GoldWorkspace | null; phase?: string | null;
} & Refresh) {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const plot = plots.find(([key]) => key === params.get("chart"))?.[0];
  const history = params.get("chart") === "history";
  function chartLink(key?: Plot | "history") {
    const next = new URLSearchParams(params);
    if (key) next.set("chart", key);
    else next.delete("chart");
    const search = next.toString();
    return `${location.pathname}${search ? "?" + search : ""}#market-cross-asset`;
  }

  const quotes = <CrossAssetQuotes metrics={observations} workspace={workspace} phase={phase} history={history} />;
  const navigation = <nav className="market-chart-views" aria-label="行情图表">
    <Link to={chartLink()} replace aria-current={!plot && !history ? "page" : undefined}>关键变化</Link>
    <Link to={chartLink("history")} replace aria-current={history ? "page" : undefined}>历史对照</Link>
    {plots.map(([key, label]) => <Link key={key} to={chartLink(key)} replace
      aria-current={plot === key ? "page" : undefined}>{label}</Link>)}
    <Link to="/rates-dollar?section=curve">美债曲线 <ArrowUpRight size={13} aria-hidden="true" /></Link>
  </nav>;
  if (!history && !plot) return <section className="cross-asset-panel" aria-label="影响黄金的关键变化">
    {quotes}
    <div className="cross-asset-heading market-chart-bar">
      {navigation}
      <button type="button" className="v338-btn v338-btn-sm" onClick={refresh.onRefresh} disabled={refresh.refreshing}>
        <RefreshCw size={13} aria-hidden="true" />刷新行情
      </button>
    </div>
    {children}
  </section>;
  if (!plot) return <CrossAssetPanel navigation={navigation} quotes={quotes} observations={observations} {...refresh} />;
  return <section className="cross-asset-panel" aria-label="单项指标走势">
    {navigation}
    {plot === "rates" && policy}
    <AssetHistory plot={plot} {...refresh} />
  </section>;
}
