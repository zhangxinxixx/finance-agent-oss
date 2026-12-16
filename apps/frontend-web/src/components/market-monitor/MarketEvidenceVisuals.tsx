import { useState } from "react";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { MarketMonitorHistoryTimeframe } from "@/hooks/useMarketMonitor";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { HistoryObservationPanel } from "./HistoryObservationPanel";
import { findMetric, formatMetricValue, marketMonitorStatusLabel, textOrDash } from "./format";
import { changeDirection, formatSignedChange, isDisplayable, metricChangeUnit, sampleWindow } from "./marketMonitorQuality";

type View = "changes" | "history" | "yields" | "etf";
const VIEWS: Array<{ value: View; label: string }> = [
  { value: "changes", label: "变化证据" },
  { value: "history", label: "历史观测" },
  { value: "yields", label: "美债期限" },
  { value: "etf", label: "ETF 披露" },
];

function ChangeObservations({ metrics }: { metrics: MarketMonitorMetric[] }) {
  const items = [
    { key: "REAL_10Y", label: "10年实际利率" },
    { key: "DXY", label: "美元指数" },
    { key: "XAUUSD", label: "黄金现货" },
    { key: "GLD_HOLDINGS", label: "GLD 官方持仓" },
  ];
  return <div className="market-change-view">
    <p className="market-visuals-note">后端周变化按各自单位列示；接口未提供统一起止时间，不能横向比较幅度或推断因果。</p>
    {items.map((item) => {
      const metric = findMetric(metrics, item.key);
      const present = isDisplayable(metric);
      const direction = present ? changeDirection(metric.one_week_change) : "missing";
      const unit = present ? metricChangeUnit(metric) : null;
      return <div className="market-change-row" key={item.key}>
        <div><strong>{item.label}</strong><span>{item.key} · 观测 {present ? textOrDash(metric.latest_date, "日期未提供") : "未提供"}</span></div>
        <div className={`market-change-value market-evidence-change--${direction}`}>{direction === "missing" ? "周变化未提供" : `${formatSignedChange(metric?.one_week_change ?? null)} ${unit ?? "单位待核验"}`}</div>
        <span className="market-change-status">{present ? marketMonitorStatusLabel(metric.status) : "不可用"}</span>
      </div>;
    })}
    <p className="market-visuals-note">变化值不能代替来源时效、同窗核验或正式研究判断。</p>
  </div>;
}

export function YieldObservations({ metrics }: { metrics: MarketMonitorMetric[] }) {
  const terms = [
    { key: "US02Y", label: "2年" },
    { key: "US10Y", label: "10年" },
    { key: "US30Y", label: "30年" },
  ].map((term) => ({ ...term, metric: findMetric(metrics, term.key) }));
  const points = terms.flatMap((term, index) => {
    const metric = term.metric;
    if (!isDisplayable(metric) || !["%", "percent", "pct"].includes(metric.unit)) return [];
    if (typeof metric.latest_value === "string" && !metric.latest_value.trim()) return [];
    const value = typeof metric.latest_value === "number" ? metric.latest_value : Number(metric.latest_value);
    return Number.isFinite(value) ? [{ index, value, metric }] : [];
  });
  const window = sampleWindow(points.map((point) => point.metric));
  const validDates = window.earliest !== null;
  const min = points.length ? Math.min(...points.map((point) => point.value)) : 0;
  const max = points.length ? Math.max(...points.map((point) => point.value)) : 0;
  const padding = Math.max((max - min) * 0.2, 0.1);
  const low = min - padding;
  const high = max + padding;
  const x = (index: number) => 100 + index * 150;
  const y = (value: number) => 130 - (value - low) / (high - low) * 100;

  return <div className="market-yield-view">
    <div className="market-visuals-note">期限点位使用各指标的最新观测；日期不一致或缺失时不连线。单位：%</div>
    {points.length ? <svg viewBox="0 0 500 165" role="img" aria-label="美债期限收益率点位，各项观测日期见下方">
      <line x1="70" y1="30" x2="430" y2="30" stroke="var(--border)" strokeDasharray="4 4" />
      <line x1="70" y1="130" x2="430" y2="130" stroke="var(--border)" strokeDasharray="4 4" />
      <text x="8" y="34" fill="var(--fg-3)" fontSize="12">{high.toFixed(2)}%</text>
      <text x="8" y="134" fill="var(--fg-3)" fontSize="12">{low.toFixed(2)}%</text>
      {points.length === terms.length && window.sameDay && validDates ? <polyline fill="none" stroke="var(--brand)" strokeWidth="2" points={points.map((point) => `${x(point.index)},${y(point.value)}`).join(" ")} /> : null}
      {points.map((point) => <circle key={point.index} cx={x(point.index)} cy={y(point.value)} r="4" fill="var(--brand)"><title>{`${terms[point.index].label} ${point.value}% · ${textOrDash(point.metric.latest_date, "日期未提供")}`}</title></circle>)}
      {terms.map((term, index) => <text key={term.key} x={x(index)} y="157" textAnchor="middle" fill="var(--fg-3)" fontSize="12">{term.label}</text>)}
    </svg> : <p className="market-visuals-empty">没有可绘制的收益率百分比读数。</p>}
    <div className="market-yield-terms">{terms.map((term) => <div key={term.key}>
      <span>{term.label} · {term.key}</span>
      <strong className="fa-num">{isDisplayable(term.metric) ? `${formatMetricValue(term.metric.latest_value, 3)} ${term.metric.unit === "%" || term.metric.unit === "percent" || term.metric.unit === "pct" ? "%" : "（单位待核验）"}` : "—"}</strong>
      <small>{isDisplayable(term.metric) ? `${textOrDash(term.metric.latest_date, "日期未提供")} · ${marketMonitorStatusLabel(term.metric.status)}` : "暂无观测"}</small>
    </div>)}</div>
    <p className="market-visuals-note">{points.length === terms.length && window.sameDay && validDates ? `同日观测：${window.text}。` : "未形成完整同日曲线；已提供的点位分别展示。"} 状态正常不代表实时。</p>
  </div>;
}

export function MarketEvidenceVisuals({ metrics, history, timeframe, onTimeframeChange }: {
  metrics: MarketMonitorMetric[];
  history: MarketMonitorHistoryResponse | null;
  timeframe: MarketMonitorHistoryTimeframe;
  onTimeframeChange: (timeframe: MarketMonitorHistoryTimeframe) => void;
}) {
  const [view, setView] = useState<View>("changes");
  const source = history?.series_sources?.GLD_HOLDINGS;
  return <section className="market-visuals" aria-labelledby="market-visuals-title" data-testid="overview-main-chart">
    <div className="market-section-heading"><div><h2 id="market-visuals-title">市场变化与结构</h2><p>独立单位 · 真实观测 · 缺口不填补</p></div></div>
    <div className="market-visuals-frame">
      <div className="market-visuals-toolbar">
        <div><h3>{view === "changes" ? "各项周变化" : view === "history" ? "历史观测" : view === "yields" ? "美债期限点位" : "GLD 官方持仓"}</h3><p>{view === "changes" ? "分别核对变化、单位和观测日期" : view === "history" ? "各指标独立刻度，不比较曲线高度" : view === "yields" ? "比较各期限的读数和观测日期" : "按披露日查看持仓，不用缺失值补零"}</p></div>
        <div className="market-visuals-switch" role="group" aria-label="市场图表视图">{VIEWS.map((item) => <button type="button" key={item.value} aria-pressed={view === item.value} onClick={() => setView(item.value)}>{item.label}</button>)}</div>
      </div>
      {view === "changes" ? <ChangeObservations metrics={metrics} /> : view === "yields" ? <YieldObservations metrics={metrics} /> : <>
        {view === "etf" ? <p className="market-visuals-note market-visuals-source">来源：{source ? `${source.source} · ${source.symbol}` : "历史序列来源未提供"}；单基金持仓不代表全球 ETF 资金流。</p> : null}
        <HistoryObservationPanel history={history} metrics={metrics} timeframe={timeframe} onTimeframeChange={onTimeframeChange} seriesKeys={view === "etf" ? ["GLD_HOLDINGS"] : undefined} />
      </>}
    </div>
  </section>;
}
