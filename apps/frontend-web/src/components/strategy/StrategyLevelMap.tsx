import type { LiveStrategyResponse, LiveStrategySetup } from "@/types/live-strategy";
import { AnalysisChartEmpty, AnalysisChartFrame, ChartPoint, scaleLinear, visualDomain } from "@/components/charts/AnalysisChart";
import { beijingTime } from "@/components/dashboard/DashboardResearchBriefModel";

interface StrategyLevelMapProps {
  data: LiveStrategyResponse;
  blocked: boolean;
  reviewOnly: boolean;
}

interface MapMarker {
  id: string;
  label: string;
  value: number;
  kind: "price" | "entry" | "level" | "risk" | "target" | "range";
  detail?: string;
  range?: [number, number];
  trackOffset?: number;
}

const ROLE_LABELS: Record<string, string> = {
  primary_resistance: "主压力",
  secondary_resistance: "次级压力",
  primary_support: "主支撑",
  secondary_support: "次级支撑",
  gamma_flip: "伽马转换带",
  magnet_pin: "磁吸位",
  tail_protection: "尾部保护",
  volatility_hub: "波动枢纽",
};

const COORDINATE_SPOT = "XAUUSD spot";

function isSpotCoordinate(level: { coordinate_space?: unknown; instrument?: unknown }): boolean {
  const coordinate = typeof level.coordinate_space === "string" ? level.coordinate_space : null;
  const instrument = typeof level.instrument === "string" ? level.instrument.trim().toUpperCase() : "";
  // Legacy read models omit coordinate metadata. Explicit futures metadata
  // must never acquire spot eligibility through that compatibility path.
  return !/^(?:M?GC)(?:\b|[A-Z]\d)/.test(instrument) && (!coordinate || coordinate === COORDINATE_SPOT);
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function numberText(value: number | null | undefined, digits = 2): string {
  return finite(value) ? value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }) : "—";
}

function rangeText(value: [number, number] | null): string {
  return value && finite(value[0]) && finite(value[1]) ? `${numberText(value[0])} – ${numberText(value[1])}` : "—";
}

function levelValue(level: Record<string, unknown>): number | null {
  if (finite(level.reference_price)) return level.reference_price;
  if (finite(level.value)) return level.value;
  if (finite(level.strike)) return level.strike;
  const band = level.band;
  if (band && typeof band === "object" && !Array.isArray(band)) {
    const lower = (band as Record<string, unknown>).lower;
    const upper = (band as Record<string, unknown>).upper;
    if (finite(lower) && finite(upper)) return (lower + upper) / 2;
  }
  return null;
}

function levelRole(level: Record<string, unknown>): string {
  const role = typeof level.role === "string" ? level.role : null;
  return role ? ROLE_LABELS[role] ?? "结构参考位" : "结构位";
}

function levelRange(level: Record<string, unknown>): [number, number] | undefined {
  if (!level.band || typeof level.band !== "object" || Array.isArray(level.band)) return undefined;
  const band = level.band as Record<string, unknown>;
  return finite(band.lower) && finite(band.upper) ? [band.lower, band.upper] : undefined;
}

function targetLabel(value: string | null, index: number): string {
  const normalized = value?.trim().toUpperCase();
  if (normalized === "TP1") return "目标1（TP1）";
  if (normalized === "TP2") return "目标2（TP2）";
  if (normalized === "TP3") return "目标3（TP3）";
  return value?.trim() || `目标 ${index + 1}`;
}

function spotLevels(data: LiveStrategyResponse): Array<{ level: Record<string, unknown>; value: number }> {
  return data.market_state.key_levels
    .filter(isSpotCoordinate)
    .map((level) => ({ level, value: levelValue(level) }))
    .filter((item): item is { level: Record<string, unknown>; value: number } => finite(item.value));
}

function activeSetup(data: LiveStrategyResponse): LiveStrategySetup | null {
  if (data.active_scenario !== "long" && data.active_scenario !== "short") return null;
  return data.setups.find((setup) => setup.direction === data.active_scenario) ?? null;
}

function markerList(data: LiveStrategyResponse): MapMarker[] {
  const markers: MapMarker[] = [];
  if (finite(data.live_market.price)) {
    markers.push({ id: "spot-price", label: "现货价格", value: data.live_market.price, kind: "price" });
  }
  const nearest = data.market_state.nearest_level;
  if (nearest && isSpotCoordinate(nearest) && finite(nearest.value)) {
    markers.push({ id: "nearest", label: "最近关键位", value: nearest.value, kind: "level", detail: nearest.role ? ROLE_LABELS[nearest.role] ?? "结构参考位" : undefined });
  }
  const setup = activeSetup(data);
  if (setup?.entry_zone && finite(setup.entry_zone[0]) && finite(setup.entry_zone[1])) {
    markers.push({ id: "entry", label: "入场区", value: (setup.entry_zone[0] + setup.entry_zone[1]) / 2, kind: "entry", range: setup.entry_zone });
  }
  if (finite(setup?.invalidation_level)) {
    markers.push({ id: "invalidation", label: "失效位", value: setup.invalidation_level, kind: "risk" });
  }
  if (finite(setup?.stop_reference) && setup?.stop_reference !== setup.invalidation_level) {
    markers.push({ id: "stop", label: "止损参考", value: setup.stop_reference, kind: "risk" });
  }
  setup?.targets.forEach((target, index) => {
    if (finite(target.price)) markers.push({ id: `target-${index}`, label: targetLabel(target.label, index), value: target.price, kind: "target", detail: target.source_role ? ROLE_LABELS[target.source_role] ?? "结构参考位" : undefined });
  });
  if (data.no_trade.range && finite(data.no_trade.range[0]) && finite(data.no_trade.range[1])) {
    markers.push({ id: "no-trade", label: "观望区间", value: (data.no_trade.range[0] + data.no_trade.range[1]) / 2, kind: "range", range: data.no_trade.range });
  }
  return markers;
}

function markerColor(kind: MapMarker["kind"]): string {
  if (kind === "price") return "var(--brand)";
  if (kind === "risk") return "var(--market-down)";
  if (kind === "target") return "var(--market-up)";
  if (kind === "entry") return "var(--chart-2)";
  if (kind === "range") return "var(--fg-meta)";
  return "var(--chart-1)";
}

/**
 * Keep coincident roles visible. Lower-priority roles are painted first, while
 * the small horizontal offset keeps their point and leader from sharing one
 * pixel. The price coordinate and displayed value remain unchanged.
 */
function markerDrawPriority(kind: MapMarker["kind"]): number {
  if (kind === "range") return 0;
  if (kind === "level") return 1;
  if (kind === "entry") return 2;
  if (kind === "price") return 3;
  if (kind === "target") return 4;
  return 5;
}

function withVisualTracks(markers: MapMarker[]): MapMarker[] {
  const groups = new Map<number, MapMarker[]>();
  markers.forEach((marker) => {
    const group = groups.get(marker.value) ?? [];
    group.push(marker);
    groups.set(marker.value, group);
  });
  const offsets = new Map<string, number>();
  groups.forEach((group) => {
    const ordered = group.slice().sort((left, right) =>
      markerDrawPriority(left.kind) - markerDrawPriority(right.kind) || left.id.localeCompare(right.id));
    ordered.forEach((marker, index) => {
      offsets.set(marker.id, (index - (ordered.length - 1) / 2) * 10);
    });
  });
  return markers.map((marker) => ({ ...marker, trackOffset: offsets.get(marker.id) ?? 0 }));
}

function markerLabel(marker: MapMarker): string {
  return marker.detail ? `${marker.label} · ${marker.detail}` : marker.label;
}

export function StrategyLevelMap({ data, blocked, reviewOnly }: StrategyLevelMapProps) {
  const levels = spotLevels(data);
  const markers = withVisualTracks([
    ...markerList(data),
    ...levels.map(({ level, value }, index): MapMarker => ({
      id: `structure-${index}`, label: levelRole(level), value, kind: "level", range: levelRange(level),
    })),
  ].filter((marker, index, all) => all.findIndex(other =>
    other.value === marker.value && other.label === marker.label && other.kind === marker.kind) === index));
  const values = markers.flatMap(marker => marker.range ?? [marker.value]);
  if (values.length === 0) {
    return (
      <AnalysisChartFrame className="strategy-level-map" title="黄金价格结构 · 关键位地图" subtitle="现货结构 · XAUUSD" status={<span>暂无可绘制点位</span>}>
        <AnalysisChartEmpty message="尚无可核验的现货价格或结构位；不生成走势、区间或预测线。" />
      </AnalysisChartFrame>
    );
  }

  const baseDomain = visualDomain(values);
  const padding = Math.max((baseDomain[1] - baseDomain[0]) * 0.08, 0.5);
  const domain: [number, number] = [baseDomain[0] - padding, baseDomain[1] + padding];
  const top = 24;
  const isSparse = markers.length <= 2;
  const bottom = Math.max(284, Math.ceil(markers.length / 2) * 38 + 24);
  const axisX = 72;
  const scale = (value: number) => scaleLinear(value, domain, [bottom, top]);
  // Label lanes may move to avoid collisions; leaders retain the exact price
  // coordinate. This changes annotation layout only, never a price value.
  const annotations = markers.slice().sort((a, b) =>
    b.value - a.value || markerDrawPriority(a.kind) - markerDrawPriority(b.kind) || a.id.localeCompare(b.id)).map((marker, index) => ({
    marker, lane: index % 2, y: scale(marker.value),
  }));
  for (const lane of [0, 1]) {
    const rows = annotations.filter(item => item.lane === lane);
    rows.forEach((item, index) => { item.y = Math.max(item.y, index ? rows[index - 1].y + 38 : top + 4); });
    for (let index = rows.length - 1; index >= 0; index -= 1) {
      rows[index].y = Math.min(rows[index].y, index === rows.length - 1 ? bottom - 12 : rows[index + 1].y - 38);
    }
  }
  const axisTicks = [domain[1], domain[0] + (domain[1] - domain[0]) * 0.75, domain[0] + (domain[1] - domain[0]) * 0.5, domain[0] + (domain[1] - domain[0]) * 0.25, domain[0]];
  const nearest = data.market_state.nearest_level && isSpotCoordinate(data.market_state.nearest_level) ? data.market_state.nearest_level.value : null;
  const stateLabel = blocked ? (reviewOnly ? "上次观测 · 仅供复盘" : "当前不可核验") : "现货结构位";
  const excludedLevels = data.market_state.key_levels.length > levels.length;

  return (
    <AnalysisChartFrame
      className={`strategy-level-map${blocked ? " is-degraded" : ""}`}
      title="黄金价格结构 · 关键位地图"
      subtitle="现货结构 · XAUUSD · 单位 USD/oz · 无时间轴"
      status={<span>{stateLabel}</span>}
      legend={[
        { label: "现货价格", color: markerColor("price") },
        { label: "入场区", color: markerColor("entry") },
        { label: "结构参考位", color: markerColor("level") },
        { label: "失效 / 风险", color: markerColor("risk") },
        { label: "目标位", color: markerColor("target") },
      ]}
      summary={blocked ? "当前资格已降级，图中历史字段仅供复盘，不形成新的触发判断。" : nearest && finite(data.live_market.price) ? `当前价格 ${numberText(data.live_market.price)}；最近关键位 ${numberText(nearest)}，其余点位保留原始角色。` : "已绘制返回的现货结构点；缺少的点位不作推断。"}
      source={<>{excludedLevels ? "现货结构字段；非现货坐标与缺值结构位未绘制" : "现货结构字段"}</>}
      observedAt={<>价格观测 {beijingTime(data.live_market.timestamps.quote_cache ?? data.live_market.timestamps.canonical_closed_at ?? data.live_market.timestamps.canonical)}</>}
    >
      <div className={`strategy-level-map-canvas${blocked ? " is-degraded" : ""}${isSparse ? " is-sparse" : ""}`}>
        <svg className={`analysis-chart-svg strategy-level-map-svg${isSparse ? " is-sparse" : ""}`} style={{ height: bottom + 36 }} viewBox={`0 0 760 ${bottom + 36}`} role="img" aria-label="现货黄金关键价位垂直轴">
          <line x1={axisX} y1={top} x2={axisX} y2={bottom} className="chart-axis" />
          {axisTicks.map((tick) => {
            const y = scale(tick);
            return <g key={tick}><line x1={axisX - 8} y1={y} x2={720} y2={y} className="chart-grid" /><text x={axisX - 14} y={y + 4} textAnchor="end">{numberText(tick)}</text></g>;
          })}
          {markers.filter(marker => marker.range).map(marker => (
            <rect key={`band-${marker.id}`} x={axisX - (marker.kind === "entry" ? 8 : 20)} y={Math.min(scale(marker.range![0]), scale(marker.range![1]))} width="10" height={Math.max(2, Math.abs(scale(marker.range![0]) - scale(marker.range![1])))} className="strategy-level-range" style={{ fill: markerColor(marker.kind), fillOpacity: 0.2, stroke: markerColor(marker.kind) }} />
          ))}
          {annotations.map(({ marker, lane, y: labelY }) => {
            const y = scale(marker.value);
            const labelX = lane === 0 ? 140 : 438;
            const pointX = axisX + (marker.trackOffset ?? 0);
            const valueLabel = marker.range ? rangeText(marker.range) : numberText(marker.value);
            return <ChartPoint label={`${markerLabel(marker)} ${valueLabel} USD/oz`} key={marker.id}>
              <g data-marker-id={marker.id} data-marker-kind={marker.kind}>
                <polyline points={`${pointX},${y} ${labelX - 24},${y} ${labelX - 10},${labelY}`} fill="none" style={{ stroke: markerColor(marker.kind), opacity: 0.65 }} />
                <circle cx={pointX} cy={y} r={marker.kind === "price" ? 5 : 4} style={{ fill: markerColor(marker.kind) }} />
                <text x={labelX} y={labelY - 3} className="chart-value" style={{ fill: markerColor(marker.kind) }}>{marker.label}</text>
                <text x={labelX} y={labelY + 14} style={{ fill: markerColor(marker.kind) }}>{valueLabel}</text>
              </g>
            </ChartPoint>;
          })}
        </svg>
      </div>
    </AnalysisChartFrame>
  );
}
