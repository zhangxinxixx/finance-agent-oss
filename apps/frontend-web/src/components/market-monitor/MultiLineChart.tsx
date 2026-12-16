import type { MarketMonitorMetric } from "@/types/market-monitor";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { MarketMonitorHistoryTimeframe } from "@/hooks/useMarketMonitor";
import { TradingViewChart } from "@/components/charts/TradingViewChart";
import { ChartReadingGuide } from "@/components/shared/ChartReadingGuide";
import { MultiLineChartLegend } from "./MultiLineChartLegend";
import { HistoryObservationPanel } from "./HistoryObservationPanel";
import { useState } from "react";

interface MultiLineChartProps {
  metrics: MarketMonitorMetric[];
  history?: MarketMonitorHistoryResponse | null;
  className?: string;
  activeTimeframe?: MarketMonitorHistoryTimeframe;
  onTimeframeChange?: (value: MarketMonitorHistoryTimeframe) => void;
}

export function MultiLineChart({ metrics, history, className = "", activeTimeframe = "1D", onTimeframeChange }: MultiLineChartProps) {
  const [externalChartOpen, setExternalChartOpen] = useState(false);
  return (
    <div className={className}>
      <div className="market-monitor-chart-shell">
        <MultiLineChartLegend metrics={metrics} seriesData={[]} statusText="最新指标观测，与历史序列分别读取" />
        <HistoryObservationPanel history={history} metrics={metrics} timeframe={activeTimeframe} onTimeframeChange={onTimeframeChange} />
        <details onToggle={(event) => setExternalChartOpen(event.currentTarget.open)} className="border-t border-[var(--border-faint)] px-3 py-2 text-[length:var(--type-caption)] text-[var(--fg-3)]">
          <summary className="cursor-pointer py-1 fa-label text-[var(--brand)]">
            外部看盘（TradingView，辅助参考，非定价传导证据）
          </summary>
          {externalChartOpen ? <div className="mt-2 space-y-2">
            <TradingViewChart />
            <ChartReadingGuide
              className="border-b border-[var(--border-faint)] px-3 py-2 text-[length:var(--type-caption)] text-[var(--fg-3)]"
              question="现货黄金（XAUUSD）的价格结构与所选周期。"
              reference="主图由 TradingView 提供；下方为系统历史指标。"
              interpretation="高低点只描述外部图表中的价格路径，不单独构成策略触发。"
              limits={["图表与报告可能采用不同数据时点，请以报告标注为准。"]}
            />
          </div> : null}
        </details>
      </div>
    </div>
  );
}

export default MultiLineChart;
