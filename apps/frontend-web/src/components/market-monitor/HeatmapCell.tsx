import type { MarketMonitorMetric } from "@/types/market-monitor";
import { findMetric } from "./format";
import { heatmapCellState, type HeatmapCell as Cell } from "./heatmapModel";

export function HeatmapCell({ cell, metrics }: { cell: Cell; metrics: MarketMonitorMetric[] }) {
  const state = heatmapCellState(findMetric(metrics, cell.key));
  return <div data-heatmap-cell={cell.key} data-heatmap-kind={state.kind}
    data-direction={state.kind === "directional" ? state.direction : "flat"}
    title={`${cell.name}（${cell.symbol}）· 观测 ${state.dateText}`}>
    <div>{cell.name}<span>{state.dateText}</span></div>
    <div><strong>{state.valueText}</strong>{state.unitText}</div>
    <div><b>周变化 {state.changeText}</b>{state.badge && <span>{state.badge}</span>}</div>
  </div>;
}
