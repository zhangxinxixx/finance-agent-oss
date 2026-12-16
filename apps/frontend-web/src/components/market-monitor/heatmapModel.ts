import type { MarketMonitorMetric } from "@/types/market-monitor";
import {
  changeDirection,
  changeNumber,
  formatSignedChange,
  isDisplayable,
  metricChangeUnit,
  shortDate,
  type ChangeDirection,
} from "./marketMonitorQuality";
import { formatMetricValue, marketMonitorUnitLabel } from "./format";

export interface HeatmapCell {
  key: string;
  name: string;
  symbol: string;
  group: "rates" | "liquidity" | "dollar" | "metals" | "funding";
}

export interface HeatmapGroup {
  key: HeatmapCell["group"];
  title: string;
  cells: HeatmapCell[];
}

export const HEATMAP_GROUPS: HeatmapGroup[] = [
  {
    key: "rates",
    title: "利率",
    cells: [
      { key: "US10Y", name: "10年名义利率", symbol: "US10Y", group: "rates" },
      { key: "US02Y", name: "2年名义利率", symbol: "US02Y", group: "rates" },
      { key: "REAL_10Y", name: "10年实际利率", symbol: "REAL_10Y", group: "rates" },
      { key: "T10YIE", name: "10年通胀预期", symbol: "T10YIE", group: "rates" },
      { key: "YIELD_SPREAD_2Y_3M", name: "短端利差", symbol: "2Y-3M", group: "rates" },
    ],
  },
  {
    key: "liquidity",
    title: "流动性",
    cells: [
      { key: "TGA", name: "财政账户", symbol: "TGA", group: "liquidity" },
      { key: "REPO", name: "逆回购", symbol: "REPO", group: "liquidity" },
      { key: "FED_BS", name: "联储资产负债表", symbol: "FedBS", group: "liquidity" },
    ],
  },
  { key: "dollar", title: "美元", cells: [{ key: "DXY", name: "美元指数", symbol: "DXY", group: "dollar" }] },
  {
    key: "metals",
    title: "贵金属",
    cells: [
      { key: "XAUUSD", name: "现货黄金", symbol: "XAUUSD", group: "metals" },
      { key: "XAGUSD", name: "现货白银", symbol: "XAGUSD", group: "metals" },
    ],
  },
  {
    key: "funding",
    title: "风险偏好",
    cells: [
      { key: "SPX", name: "标普500", symbol: "SPX", group: "funding" },
      { key: "VIX", name: "波动率指数", symbol: "VIX", group: "funding" },
      { key: "BTC", name: "比特币", symbol: "BTC", group: "funding" },
    ],
  },
];

export type HeatmapCellKind = "directional" | "no-change" | "unverified" | "unit-unknown" | "missing";

export interface HeatmapCellState {
  kind: HeatmapCellKind;
  direction: ChangeDirection;
  valueText: string;
  unitText: string;
  changeText: string;
  dateText: string;
  badge: string | null;
}

/**
 * 颜色只表示方向。各指标变化单位不同（百分点/十亿美元/点/张），
 * 因此不分强弱深浅，也不跨格比较幅度。
 */
export function heatmapCellState(metric: MarketMonitorMetric | undefined): HeatmapCellState {
  if (!metric || !isDisplayable(metric)) {
    return { kind: "missing", direction: "missing", valueText: "—", unitText: "", changeText: "—", dateText: "—", badge: "缺失" };
  }
  const unit = metricChangeUnit(metric);
  const unitText = marketMonitorUnitLabel(metric.unit);
  const base = {
    valueText: formatMetricValue(metric.latest_value, 3),
    unitText: unitText === "单位未提供" || unitText === "单位待确认" ? "" : unitText,
    dateText: shortDate(metric.latest_date),
  };
  const badge = metric.status === "warn" ? "近期值" : metric.status === "error" ? "读取失败" : metric.status === "info" ? "待核验" : null;
  const direction = changeDirection(metric.one_week_change);
  if (badge) {
    return { ...base, kind: "unverified", direction, changeText: formatSignedChange(metric.one_week_change), badge };
  }
  if (direction === "missing") {
    return { ...base, kind: "no-change", direction, changeText: "—", badge: null };
  }
  if (!unit) {
    return { ...base, kind: "unit-unknown", direction, changeText: formatSignedChange(metric.one_week_change), badge: "单位待核验" };
  }
  const num = changeNumber(metric.one_week_change);
  return {
    ...base,
    kind: direction === "flat" || num === 0 ? "no-change" : "directional",
    direction,
    changeText: `${formatSignedChange(metric.one_week_change)} ${unit}`,
    badge: null,
  };
}
