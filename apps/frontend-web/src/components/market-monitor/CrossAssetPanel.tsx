import type { ReactNode } from "react";
import { useCrossAssetMonitor } from "@/hooks/useMarketMonitor";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { buildCrossAssetSeries, CROSS_ASSETS, crossAssetBeijingTime, crossAssetWindowError } from "./crossAssetModel";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { isDisplayable } from "./marketMonitorQuality";
import { CrossAssetChart } from "./CrossAssetChart";

export function CrossAssetPanel({ quotes, navigation, observations, onRefresh, refreshing }: {
  observations?: MarketMonitorMetric[];
  quotes?: ReactNode; navigation?: ReactNode; onRefresh?: () => void; refreshing?: boolean;
}) {
  const state = useCrossAssetMonitor();
  const { history, calendar } = state;
  const contractError = history ? crossAssetWindowError(history, state.window) : null;
  const series = history && !contractError ? CROSS_ASSETS.map(asset => buildCrossAssetSeries(history, asset.key)) : [];
  const partial = history?.degraded || series.some(item => {
    const observation = observations?.find(metric => metric.key === item.key);
    const last = item.points[item.points.length - 1];
    return !last || (isDisplayable(observation) && observation.latest_date && last.date < observation.latest_date.slice(0, 10));
  });
  const asOf = history?.window?.as_of ? Date.parse(history.window.as_of) : NaN;
  const stale = Number.isFinite(asOf) && Date.now() - asOf > 36 * 3_600_000;
  return <section className="cross-asset-panel" aria-label="30／90 天跨资产主图" aria-busy={state.historyLoading || state.calendarLoading}>
    {quotes}
    <div className="cross-asset-heading market-chart-bar">
      {navigation}
      <div className="cross-asset-controls" role="group" aria-label="跨资产精确天数窗口">
        {(["30D", "90D"] as const).map(window => <button type="button" key={window} aria-pressed={state.window === window} onClick={() => state.setWindow(window)}>{window === "30D" ? "30 天" : "90 天"}</button>)}
        <button type="button" disabled={refreshing || state.historyLoading || state.calendarLoading} onClick={() => { onRefresh?.(); state.refetch(); }}>刷新行情</button>
      </div>
    </div>
    <div className="cross-asset-status" role="status">
      {(state.historyError || contractError || state.historyLoading || !series.some(item => item.points.length) || partial) &&
        <FAStatusPill tone={state.historyError || contractError ? "down" : state.historyLoading ? "info" : "warn"}>
          {state.historyLoading ? "历史窗口加载中" : state.historyError || contractError ? "历史窗口不可用" : !history?.series.length ? "历史窗口为空" : !series.some(item => item.points.length) ? "没有合格可绘制观测" : "历史部分可用"}
        </FAStatusPill>}
      {stale && !contractError && <FAStatusPill tone="warn">历史读取截至时间陈旧</FAStatusPill>}
      {state.calendarLoading ? <span>事件加载中</span> : state.calendarError ? <span role="alert">{state.calendarError}</span>
        : calendar?.is_stale ? <FAStatusPill tone="warn">事件窗口陈旧</FAStatusPill>
        : calendar?.status === "partial" ? <span>事件部分可用</span>
        : !calendar || !["ok", "available"].includes(calendar.status) ? <span>事件可用性未核验</span> : null}
    </div>
    {history && !contractError ?
      <CrossAssetChart key={`${state.window}-${history.generated_at}`} series={series} calendar={calendar}
        startDate={history.window!.start_date!} endDate={history.window!.end_date!}
        timing={`行情截止 ${crossAssetBeijingTime(history.window?.as_of)}，生成于 ${crossAssetBeijingTime(history.generated_at)}。日历生成于 ${crossAssetBeijingTime(calendar?.generated_at)}。`}
      />
      : <div className="cross-asset-empty-frame" role="status" aria-label="跨资产图框，暂无可绘制窗口">
      <strong>黄金 / 美元指数 / Brent</strong>
      <p>{state.historyLoading ? "正在读取历史窗口" : state.historyError ?? contractError ?? "暂无可核验的历史走势。"}</p>
    </div>}
  </section>;
}
