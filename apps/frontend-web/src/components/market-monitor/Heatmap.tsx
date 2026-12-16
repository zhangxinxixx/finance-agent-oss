import type { MarketMonitorMetric } from "@/types/market-monitor";
import { HeatmapCell } from "./HeatmapCell";
import { HEATMAP_GROUPS } from "./heatmapModel";

export function Heatmap({ metrics }: { metrics: MarketMonitorMetric[] }) {
  return <div className="market-heat">
    <p data-heatmap-legend>颜色仅表示各指标相对一周前的变化方向，单位不同，不可横向比较幅度。灰色表示持平、缺失或待核验。</p>
    {HEATMAP_GROUPS.map(group =>
      <section key={group.key} aria-label={group.title} data-heatmap-group={group.key}>
        <h4>{group.title}</h4>
        {group.cells.map(cell => <HeatmapCell key={cell.key} cell={cell} metrics={metrics} />)}
      </section>)}
  </div>;
}
