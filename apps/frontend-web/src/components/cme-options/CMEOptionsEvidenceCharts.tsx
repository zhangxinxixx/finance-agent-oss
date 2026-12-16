import { useId } from "react";
import {
  AnalysisChartEmpty,
  AnalysisChartFrame,
  ChartPoint,
  pairedFiniteSegments,
  scaleLinear,
  visualDomain,
} from "@/components/charts/AnalysisChart";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type {
  CMEOptionsDecisionLargeOiLevel,
  CMEOptionsDecisionOiChange,
  CMEOptionsDecisionResponse,
} from "@/types/cme-options";
import { formatCMEExpiryLabel, formatCompactNumber, translateDecisionText } from "./cmeOptionsFormat";

interface CMEOptionsEvidenceChartsProps {
  decision: CMEOptionsDecisionResponse;
  isRefreshing?: boolean;
  error?: Error | null;
}

const CHART_COLORS = {
  call: "var(--cme-call)",
  put: "var(--cme-put)",
  support: "var(--chart-emerald)",
  resistance: "var(--chart-rose)",
  total: "var(--chart-slate)",
  gex: "var(--chart-blue)",
  level: "var(--chart-gold)",
  spot: "var(--chart-purple)",
} as const;

function finite(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function numberText(value: number | null | undefined, digits = 0) {
  return finite(value)
    ? value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : "—";
}

function signedText(value: number | null | undefined, digits = 0) {
  if (!finite(value)) return "—";
  return `${value > 0 ? "+" : ""}${numberText(value, digits)}`;
}

function statusTone(status: CMEOptionsDecisionResponse["status"]) {
  return status === "available" ? "up" as const : status === "partial" ? "warn" as const : "dim" as const;
}

function statusLabel(status: CMEOptionsDecisionResponse["status"]) {
  return status === "available" ? "可用" : status === "partial" ? "部分可用" : "不可用";
}

export function roleLabel(value: string | null | undefined) {
  const labels: Record<string, string> = {
    primary_support: "主支撑",
    secondary_support: "次支撑",
    primary_resistance: "主阻力",
    secondary_resistance: "次阻力",
    magnet_pin: "吸附点",
    volatility_hub: "波动枢纽",
    gamma_flip: "伽马翻转",
    tail_protection: "尾部保护",
    retest_support_candidate: "回踩支撑候选",
    retest_resistance_candidate: "反抽阻力候选",
  };
  return labels[value ?? ""] ?? translateDecisionText(value ?? "价位角色待确认");
}

function levelMarkerColor(role: string | null | undefined): string {
  if (!role) return CHART_COLORS.level;
  if (role.includes("support")) return CHART_COLORS.support;
  if (role.includes("resistance")) return CHART_COLORS.resistance;
  return CHART_COLORS.level;
}

export function isGcFuturesCoordinate(value: string | null | undefined): boolean {
  const normalized = value?.trim().toLowerCase();
  return normalized === "gc_futures" || normalized === "gc_futures_points" || normalized === "gc futures";
}

export function coordinateLabel(value: string | null | undefined) {
  if (isGcFuturesCoordinate(value)) return "黄金期货（GC）";
  const normalized = value?.trim().toLowerCase();
  if (normalized === "xauusd_spot" || normalized === "xauusd spot" || normalized === "spot") return "现货黄金（XAUUSD）";
  return "坐标待核验";
}

function sourceMeta(decision: CMEOptionsDecisionResponse) {
  const sources = decision.source_refs.filter((item) => item.name || item.source_ref);
  const source = sources[0]?.name || sources[0]?.source_ref || "来源未提供";
  return {
    source: sources.length > 1 ? `${source} 等 ${sources.length} 项` : source,
    tradeDate: decision.meta.current_trade_date,
    previousDate: decision.meta.previous_trade_date,
  };
}

function ChartStatus({ decision, isRefreshing }: { decision: CMEOptionsDecisionResponse; isRefreshing?: boolean }) {
  return (
    <div className="cme-e1-chart-status">
      {isRefreshing ? <FAStatusPill tone="warn">正在刷新 · 保留上次结果</FAStatusPill> : null}
      {!isRefreshing ? <FAStatusPill tone={statusTone(decision.status)}>{statusLabel(decision.status)}</FAStatusPill> : null}
    </div>
  );
}

function ChartFooter({
  meta,
  comparison = false,
}: {
  meta: ReturnType<typeof sourceMeta>;
  comparison?: boolean;
}) {
  const dateText = comparison
    ? `当前 ${meta.tradeDate ?? "—"} · 前一交易日 ${meta.previousDate ?? "—"}`
    : `交易日 ${meta.tradeDate ?? "—"}`;
  return <span>{dateText}</span>;
}

function resolveReasonablePriceCenter(decision: CMEOptionsDecisionResponse): number | null {
  if (finite(decision.price_context.report_p0) && decision.price_context.report_p0 > 0) {
    return decision.price_context.report_p0;
  }
  const active = [
    ...decision.oi_change_rankings.largest_increases,
    ...decision.oi_change_rankings.largest_decreases,
  ]
    .map((r) => r.strike)
    .filter((s): s is number => finite(s) && s > 0 && s < 7000)
    .sort((a, b) => a - b);
  if (active.length === 0) return null;
  const mid = Math.floor(active.length / 2);
  return active.length % 2 === 1 ? active[mid] : (active[mid - 1] + active[mid]) / 2;
}

function isReasonableStrike(strike: number | null | undefined, center: number | null): boolean {
  if (!finite(strike) || strike <= 0) return false;
  if (center !== null && center > 0) {
    return strike >= center * 0.5 && strike <= center * 1.5;
  }
  return strike < 7000;
}

export function OiDistributionChart({ decision, isRefreshing }: { decision: CMEOptionsDecisionResponse; isRefreshing?: boolean }) {
  const center = resolveReasonablePriceCenter(decision);
  const rawRows = (decision.nearby_large_oi_levels.length > 0 ? decision.nearby_large_oi_levels : decision.large_oi_levels)
    .filter((row) => finite(row.strike) && (finite(row.call_oi) || finite(row.put_oi) || finite(row.total_oi)));
  const filteredRows = rawRows.filter((row) => isReasonableStrike(row.strike, center));
  const excludedCount = rawRows.length - filteredRows.length;
  const rows = filteredRows.slice(0, 8);
  const meta = sourceMeta(decision);
  const values = rows.flatMap((row) => [row.call_oi, row.put_oi, row.total_oi]).filter(finite);
  const max = visualDomain(values, true)[1];
  const rowHeight = 46;
  const width = 640;
  const chartHeight = Math.max(150, rows.length * rowHeight + 36);
  const barStart = 112;
  const barWidth = 428;
  const barScale = (value: number | null) => finite(value) ? scaleLinear(value, [0, max], [0, barWidth]) : 0;
  const valueLabel = (row: CMEOptionsDecisionLargeOiLevel) => `GC ${numberText(row.strike)}：看涨 ${numberText(row.call_oi)} 张， 看跌 ${numberText(row.put_oi)} 张， 总 OI ${numberText(row.total_oi)} 张`;

  return (
    <AnalysisChartFrame
      compact
      title="OI 分布"
      subtitle="GC 期货行权价 · 重点持仓与主战区结构"
      status={<ChartStatus decision={decision} isRefreshing={isRefreshing} />}
      legend={[{ label: "看涨 OI", color: CHART_COLORS.call }, { label: "看跌 OI", color: CHART_COLORS.put }, { label: "总 OI", color: CHART_COLORS.total }]}
      summary={rows.length > 0 ? `保留主战区重点行权价配对分布${excludedCount > 0 ? `（已过滤 ${excludedCount} 个远虚值尾部档位）` : ""}；持仓集中仅反映结构密度，不等同于自动支撑或阻力。` : undefined}
      condition="GC 行权价与 XAUUSD 现货观测严格分轴展示。"
      source={meta.source}
      observedAt={<ChartFooter meta={meta} />}
      unit="OI：张；价格：GC 期货点"
      comparisonWindow={meta.tradeDate ? `单交易日 ${meta.tradeDate}` : "未提供"}
      className="cme-e1-chart-panel"
    >
      {rows.length === 0 ? <AnalysisChartEmpty message="没有可绘制的持仓分布。" /> : (
        <svg className="analysis-chart-svg cme-e1-svg" viewBox={`0 0 ${width} ${chartHeight}`} role="img" aria-label="GC黄金期货行权价OI分布">
          {[0, 0.25, 0.5, 0.75, 1].map((ratio) => (
            <line
              key={ratio}
              x1={barStart + barWidth * ratio}
              x2={barStart + barWidth * ratio}
              y1="16"
              y2={chartHeight - 20}
              stroke="var(--chart-grid)"
              strokeDasharray={ratio === 0 ? undefined : "2 3"}
            />
          ))}
          {rows.map((row, index) => {
            const y = 30 + index * rowHeight;
            const call = finite(row.call_oi);
            const put = finite(row.put_oi);
            const totalOnly = !call && !put && finite(row.total_oi);
            return (
              <g key={`${row.expiry}-${row.strike}-${index}`}>
                {index > 0 ? <line x1="0" x2={width} y1={y - 7} y2={y - 7} stroke="var(--chart-grid)" /> : null}
                <text x="0" y={y + 10} className="chart-value">{numberText(row.strike)}</text>
                <text x="0" y={y + 33} className="cme-svg-sublabel">{formatCMEExpiryLabel(row.expiry).replace(/（.*$/, "")}</text>
                {!totalOnly ? (
                  <>
                    <rect x={barStart} y={y - 1} width={barWidth} height="8" rx="3" fill="var(--bg-subtle)" />
                    <rect x={barStart} y={y + 10} width={barWidth} height="8" rx="3" fill="var(--bg-subtle)" />
                  </>
                ) : (
                  <rect x={barStart} y={y + 4} width={barWidth} height="9" rx="3" fill="var(--bg-subtle)" />
                )}
                {call ? <ChartPoint label={`${valueLabel(row)}；看涨 OI`}><rect x={barStart} y={y - 1} width={Math.max(barScale(row.call_oi), 2)} height="8" rx="3" fill={CHART_COLORS.call} /></ChartPoint> : null}
                {put ? <ChartPoint label={`${valueLabel(row)}；看跌 OI`}><rect x={barStart} y={y + 10} width={Math.max(barScale(row.put_oi), 2)} height="8" rx="3" fill={CHART_COLORS.put} /></ChartPoint> : null}
                {totalOnly ? <ChartPoint label={`${valueLabel(row)}；总 OI`}><rect x={barStart} y={y + 4} width={Math.max(barScale(row.total_oi), 2)} height="9" rx="3" fill={CHART_COLORS.total} /></ChartPoint> : null}
                <text x={width - 2} y={y + 11} textAnchor="end" className="chart-value">{numberText(row.total_oi ?? row.call_oi ?? row.put_oi)}</text>
              </g>
            );
          })}
          <text x={barStart} y={chartHeight - 4} className="cme-svg-sublabel">0</text>
          <text x={barStart + barWidth} y={chartHeight - 4} textAnchor="end" className="cme-svg-sublabel">{numberText(max)} 张</text>
        </svg>
      )}
    </AnalysisChartFrame>
  );
}

export function DeltaOiChart({ decision, isRefreshing }: { decision: CMEOptionsDecisionResponse; isRefreshing?: boolean }) {
  const meta = sourceMeta(decision);
  const comparison = decision.oi_change_rankings.comparison_status === "available";
  const rows = [
    ...decision.oi_change_rankings.largest_increases.slice(0, 6).map((row) => ({ row, group: "增仓" })),
    ...decision.oi_change_rankings.largest_decreases.slice(0, 6).map((row) => ({ row, group: "减仓" })),
  ].filter(({ row }) => finite(row.strike) && finite(row.delta));
  const max = visualDomain(rows.map(({ row }) => row.delta), true).reduce((value, item) => Math.max(value, Math.abs(item)), 1);
  const center = 420;
  const barWidth = 170;
  const rowHeight = 28;
  const chartHeight = Math.max(150, rows.length * rowHeight + 40);
  const deltaLabel = (row: CMEOptionsDecisionOiChange, group: string) => `${group}：GC ${numberText(row.strike)}，${row.option_type}，ΔOI ${signedText(row.delta)} 张；当前 OI ${numberText(row.current_oi)} 张；前一日 ${numberText(row.previous_oi)} 张`;
  const summary = finite(decision.executive_summary.oi_delta)
    ? `区间总持仓变化 ${signedText(decision.executive_summary.oi_delta)} 张。`
    : "没有总持仓变化摘要。";

  return (
    <AnalysisChartFrame
      compact
      title="双侧 ΔOI"
      subtitle="GC 期货行权价 · 较前一交易日增减仓"
      status={<ChartStatus decision={decision} isRefreshing={isRefreshing} />}
      legend={[{ label: "增仓", color: "var(--up)" }, { label: "减仓", color: "var(--down)" }]}
      summary={comparison ? summary : undefined}
      condition={comparison ? "增仓和减仓按已保存的比较排列；缺前一交易日时不绘制。" : undefined}
      source={meta.source}
      observedAt={<ChartFooter meta={meta} comparison />}
      unit="ΔOI / OI：张；价格：GC 期货点"
      comparisonWindow={meta.tradeDate && meta.previousDate ? `${meta.previousDate} → ${meta.tradeDate}` : "未提供"}
      className="cme-e1-chart-panel"
    >
      {!comparison ? <AnalysisChartEmpty message="缺少可核验的前后交易日比较，暂不绘制 ΔOI。" /> : rows.length === 0 ? <AnalysisChartEmpty message="没有可绘制的增仓或减仓。" /> : (
        <svg className="analysis-chart-svg cme-e1-svg" viewBox={`0 0 680 ${chartHeight}`} role="img" aria-label="GC黄金期货双侧Delta OI变化">
          {[-1, -0.5, 0.5, 1].map((step) => (
            <line
              key={step}
              x1={center + barWidth * step}
              x2={center + barWidth * step}
              y1="14"
              y2={chartHeight - 20}
              stroke="var(--chart-grid)"
              strokeDasharray="2 3"
            />
          ))}
          <line x1={center} x2={center} y1="12" y2={chartHeight - 20} className="chart-axis" />
          <text x={center - barWidth} y={chartHeight - 4} className="cme-svg-sublabel">减仓 {numberText(max)} 张</text>
          <text x={center + barWidth} y={chartHeight - 4} textAnchor="end" className="cme-svg-sublabel">增仓 {numberText(max)} 张</text>
          {rows.map(({ row, group }, index) => {
            const value = row.delta as number;
            const magnitude = Math.min(barWidth, Math.abs(value) / max * barWidth);
            const isPositive = value >= 0;
            const x = isPositive ? center : center - magnitude;
            const y = 22 + index * rowHeight;
            return (
              <g key={`${row.expiry}-${row.strike}-${row.option_type}-${group}-${index}`}>
                <text x="0" y={y + 10.5} className="chart-value">{numberText(row.strike)}</text>
                <text x="54" y={y + 10.5} className="cme-svg-sublabel"><tspan data-option-side={row.option_type}>{optionTypeLabel(row.option_type)}</tspan> · {group}</text>
                <rect x={center - barWidth} y={y} width={barWidth * 2} height="13" rx="3" fill="var(--bg-subtle)" />
                <ChartPoint label={deltaLabel(row, group)}>
                  <rect x={x} y={y} width={Math.max(magnitude, 2)} height="13" rx="3" fill={isPositive ? "var(--up)" : "var(--down)"} />
                </ChartPoint>
                <text
                  x={isPositive ? x + Math.max(magnitude, 2) + 6 : x - 6}
                  y={y + 10.5}
                  textAnchor={isPositive ? "start" : "end"}
                  className={isPositive ? "cme-e1-positive chart-value" : "cme-e1-negative chart-value"}
                >
                  {signedText(value)}
                </text>
              </g>
            );
          })}
        </svg>
      )}
    </AnalysisChartFrame>
  );
}

function optionTypeLabel(value: string) {
  if (value === "CALL") return "看涨";
  if (value === "PUT") return "看跌";
  return translateDecisionText(value || "类型待确认");
}

export function GammaProfileChart({ decision, isRefreshing }: { decision: CMEOptionsDecisionResponse; isRefreshing?: boolean }) {
  const clipId = useId().replace(/:/g, "_");
  const meta = sourceMeta(decision);
  const prices = decision.gamma_profile.price_grid;
  const values = decision.gamma_profile.net_gex_values;
  const completeGrid = prices.length === values.length;
  const segments = pairedFiniteSegments(prices, values);
  const points = segments.flat();
  const xDomain = visualDomain(points.map((point) => point.x));
  const yDomain = visualDomain(points.map((point) => point.y), true);
  const left = 68;
  const right = 636;
  const top = 34;
  const bottom = 186;
  const x = (value: number) => scaleLinear(value, xDomain, [left, right]);
  const y = (value: number) => scaleLinear(value, yDomain, [bottom, top]);
  const zeroClamped = Math.max(top, Math.min(bottom, y(0)));
  const gammaZero = finite(decision.gamma_summary.gamma_zero) ? decision.gamma_summary.gamma_zero : null;
  const gammaZeroInRange = gammaZero !== null && gammaZero >= xDomain[0] && gammaZero <= xDomain[1];
  const gammaZeroX = gammaZeroInRange ? x(gammaZero) : 0;
  const gammaZeroAlignEnd = gammaZeroX > right - 165;

  return (
    <AnalysisChartFrame
      compact
      title="GEX 曲线"
      subtitle="GC 期货价格坐标 · 模型净伽马敞口曲线"
      status={<ChartStatus decision={decision} isRefreshing={isRefreshing} />}
      legend={[{ label: "净 GEX", color: CHART_COLORS.gex }, { label: "零线", color: "var(--fg-4)" }, { label: "伽马零点", color: CHART_COLORS.level }]}
      summary={points.length > 0 ? `${gammaRegimeLabel(decision.gamma_summary.regime)}；净 GEX ${formatCompactNumber(decision.gamma_summary.net_gex)}。` : undefined}
      condition="横轴完全基于 GC 期货结构坐标，不混用 XAUUSD 现货价。"
      source={meta.source}
      observedAt={<ChartFooter meta={meta} />}
      unit="GC 变动 1% 对应的美元敞口，横轴为美元/盎司"
      comparisonWindow="本期持仓，按 GC 价格逐点估算"
      className="cme-e1-chart-panel"
    >
      {points.length === 0 ? <AnalysisChartEmpty message={completeGrid ? "没有可绘制的 GEX 点。" : "GEX 价格网格与数值对不上，暂不连成曲线。"} /> : (
        <svg className="analysis-chart-svg cme-e1-svg" viewBox="0 0 680 220" role="img" aria-label="GC黄金期货净GEX曲线">
          <defs>
            <clipPath id={`${clipId}-pos`}>
              <rect x={left} y={top} width={right - left} height={Math.max(0, zeroClamped - top)} />
            </clipPath>
            <clipPath id={`${clipId}-neg`}>
              <rect x={left} y={zeroClamped} width={right - left} height={Math.max(0, bottom - zeroClamped)} />
            </clipPath>
          </defs>
          {[top, (top + bottom) / 2, bottom].map((gy, idx) => (
            <line key={idx} x1={left} x2={right} y1={gy} y2={gy} stroke="var(--chart-grid)" strokeDasharray="2 3" />
          ))}
          <line x1={left} x2={right} y1={zeroClamped} y2={zeroClamped} className="chart-axis" />
          {gammaZeroInRange ? (
            <line x1={gammaZeroX} x2={gammaZeroX} y1={top - 4} y2={bottom} stroke={CHART_COLORS.level} strokeWidth="1.5" strokeDasharray="4 3" />
          ) : null}
          {segments.filter((segment) => segment.length >= 2).map((segment) => {
            const areaPoints = `${x(segment[0].x)},${zeroClamped} ${segment.map((p) => `${x(p.x)},${y(p.y)}`).join(" ")} ${x(segment[segment.length - 1].x)},${zeroClamped}`;
            return (
              <g key={`area-${segment[0].index}`}>
                <polygon points={areaPoints} fill="var(--up)" fillOpacity="0.1" clipPath={`url(#${clipId}-pos)`} />
                <polygon points={areaPoints} fill="var(--down)" fillOpacity="0.1" clipPath={`url(#${clipId}-neg)`} />
              </g>
            );
          })}
          {segments.filter((segment) => segment.length >= 2).map((segment) => (
            <polyline data-gex-segment key={`segment-${segment[0].index}`} points={segment.map((point) => `${x(point.x)},${y(point.y)}`).join(" ")} fill="none" stroke={CHART_COLORS.gex} strokeWidth="2.2" />
          ))}
          {points.map((point) => (
            <ChartPoint key={`${point.index}-${point.x}`} label={`GC ${numberText(point.x, 1)}：净 GEX ${formatCompactNumber(point.y)}`}>
              <circle
                data-gex-point={point.index}
                cx={x(point.x)}
                cy={y(point.y)}
                r="3.4"
                stroke="var(--bg-surface)"
                strokeWidth="1.2"
                fill={point.y === 0 ? "var(--fg-4)" : point.y > 0 ? "var(--up)" : "var(--down)"}
              />
            </ChartPoint>
          ))}
          <text x={left - 8} y={top + 4} textAnchor="end" className="cme-svg-sublabel">{formatCompactNumber(yDomain[1])}</text>
          <text x={left - 8} y={bottom} textAnchor="end" className="cme-svg-sublabel">{formatCompactNumber(yDomain[0])}</text>
          <text x={left} y="208" className="cme-svg-sublabel">{numberText(xDomain[0], 1)}</text>
          <text x={right} y="208" textAnchor="end" className="cme-svg-sublabel">{numberText(xDomain[1], 1)} GC</text>
          {gammaZeroInRange ? (
            <text
              x={gammaZeroAlignEnd ? gammaZeroX - 6 : gammaZeroX + 6}
              y="18"
              textAnchor={gammaZeroAlignEnd ? "end" : "start"}
              className="chart-value cme-svg-callout"
            >
              Gamma Zero {numberText(gammaZero, 1)}
            </text>
          ) : null}
        </svg>
      )}
    </AnalysisChartFrame>
  );
}

function gammaRegimeLabel(value: string) {
  if (value === "negative_gamma") return "负伽马";
  if (value === "positive_gamma") return "正伽马";
  if (value === "flip_zone") return "伽马翻转区";
  return "伽马环境待确认";
}

export function KeyLevelsChart({ decision, isRefreshing }: { decision: CMEOptionsDecisionResponse; isRefreshing?: boolean }) {
  const meta = sourceMeta(decision);
  const levels = decision.key_levels.filter((level) => isGcFuturesCoordinate(level.coordinate_space));
  const unknownCount = decision.key_levels.length - levels.length;
  const shownLevels = levels.slice(0, 8);
  const values = shownLevels.flatMap((level) => level.band ? [level.band.lower, level.band.upper] : [level.strike]).filter(finite);
  const reference = isGcFuturesCoordinate(decision.structure_summary.reference_coordinate_space) && finite(decision.structure_summary.reference_price)
    ? decision.structure_summary.reference_price
    : null;
  const gammaZero = finite(decision.gamma_summary.gamma_zero) ? decision.gamma_summary.gamma_zero : null;
  const domain = visualDomain([...values, reference, gammaZero]);
  const left = 204;
  const right = 636;
  const top = 28;
  const rowHeight = 29;
  const chartHeight = Math.max(166, shownLevels.length * rowHeight + 52);
  const x = (value: number) => scaleLinear(value, domain, [left, right]);
  const refInRange = reference !== null && reference >= domain[0] && reference <= domain[1];
  const gzInRange = gammaZero !== null && gammaZero >= domain[0] && gammaZero <= domain[1];
  const refX = refInRange ? x(reference) : 0;
  const gzX = gzInRange ? x(gammaZero) : 0;
  const markersClose = refInRange && gzInRange && Math.abs(refX - gzX) < 130;
  const refAnchorEnd = markersClose ? refX < gzX : refX > right - 140;
  const gzAnchorEnd = markersClose ? gzX < refX : gzX > right - 140;

  return (
    <AnalysisChartFrame
      compact
      title="关键结构位"
      subtitle="黄金期货坐标 · 支撑、阻力和吸附价"
      status={<ChartStatus decision={decision} isRefreshing={isRefreshing} />}
      legend={[{ label: "支撑", color: CHART_COLORS.support }, { label: "阻力", color: CHART_COLORS.resistance }, { label: "吸附/枢纽", color: CHART_COLORS.level }, { label: "报告锚点", color: CHART_COLORS.spot }]}
      summary={decision.structure_summary.summary ? translateDecisionText(decision.structure_summary.summary) : undefined}
      condition={unknownCount > 0 ? `共 ${decision.key_levels.length} 项关键位，主图展示前 ${shownLevels.length} 项 GC 坐标价位；其余 ${unknownCount} 项保留于下方详表。` : "GC 期货结构位与 XAUUSD 现货坐标分开；区间原样展示，不用中点替代原始范围。"}
      source={meta.source}
      observedAt={<ChartFooter meta={meta} />}
      unit="价格：GC 期货点"
      comparisonWindow="未提供"
      className="cme-e1-chart-panel"
    >
      {levels.length === 0 ? <AnalysisChartEmpty message={decision.key_levels.length > 0 ? "关键位已有，但没有可核对的期货坐标，暂不绘图。" : "没有关键结构位。"} /> : (
        <svg className="analysis-chart-svg cme-e1-svg" viewBox={`0 0 680 ${chartHeight}`} role="img" aria-label="GC黄金期货关键结构位">
          {refInRange ? <line x1={refX} x2={refX} y1={top - 4} y2={chartHeight - 22} stroke={CHART_COLORS.spot} strokeWidth="1.5" strokeDasharray="4 3" /> : null}
          {gzInRange ? <line x1={gzX} x2={gzX} y1={top - 4} y2={chartHeight - 22} stroke={CHART_COLORS.gex} strokeWidth="1.5" strokeDasharray="2 4" /> : null}
          {shownLevels.map((level, index) => {
            const y = top + 6 + index * rowHeight;
            const lower = level.band?.lower ?? level.strike;
            const upper = level.band?.upper ?? level.strike;
            if (!finite(lower) || !finite(upper)) return null;
            const x1 = x(Math.min(lower, upper));
            const x2 = x(Math.max(lower, upper));
            const resolvedRole = level.dynamic_role || level.role;
            const color = levelMarkerColor(resolvedRole);
            const label = `${roleLabel(resolvedRole)}：${level.band ? `${numberText(level.band.lower, 1)}–${numberText(level.band.upper, 1)}` : numberText(level.strike, 1)}，${coordinateLabel(level.coordinate_space)}；证据 ${level.evidence.map(translateDecisionText).join("；") || "未提供"}`;
            return (
              <g key={`${level.dynamic_role}-${level.strike ?? level.band?.lower ?? index}`}>
                <line x1={left} x2={right} y1={y + 5} y2={y + 5} stroke="var(--chart-grid)" strokeDasharray="2 3" />
                <text x="0" y={y + 9} className="chart-value">{roleLabel(resolvedRole)}</text>
                <text x="104" y={y + 9} className="cme-svg-sublabel">{level.band ? `${numberText(level.band.lower, 1)}–${numberText(level.band.upper, 1)}` : numberText(level.strike, 1)}</text>
                <ChartPoint label={label}>
                  {x1 === x2
                    ? <circle cx={x1} cy={y + 5} r="5.2" fill={color} stroke="var(--bg-surface)" strokeWidth="1.4" />
                    : <rect x={x1} y={y} width={Math.max(x2 - x1, 5)} height="10" rx="3" fill={color} />}
                </ChartPoint>
              </g>
            );
          })}
          <text x={left} y={chartHeight - 5} className="cme-svg-sublabel">{numberText(domain[0], 1)}</text>
          <text x={right} y={chartHeight - 5} textAnchor="end" className="cme-svg-sublabel">{numberText(domain[1], 1)} GC</text>
          {refInRange ? (
            <text x={refAnchorEnd ? refX - 5 : refX + 5} y="16" textAnchor={refAnchorEnd ? "end" : "start"} className="chart-value cme-svg-callout">
              报告锚点 {numberText(reference, 1)}
            </text>
          ) : null}
          {gzInRange ? (
            <text x={gzAnchorEnd ? gzX - 5 : gzX + 5} y="16" textAnchor={gzAnchorEnd ? "end" : "start"} className="cme-svg-sublabel">
              零点 {numberText(gammaZero, 1)}
            </text>
          ) : null}
        </svg>
      )}
    </AnalysisChartFrame>
  );
}

function CoordinateContext({ decision }: { decision: CMEOptionsDecisionResponse }) {
  const prices = decision.price_context;
  const basisLabel = prices.basis_status === "validated" ? "基差已验证" : prices.basis_status === "unvalidated" ? "基差未验证" : "基差状态待确认";
  const reportSourceText = prices.report_p0_source ? translateDecisionText(prices.report_p0_source) : "报告价格来源未提供";
  const basisReasonText = prices.basis_reason ? translateDecisionText(prices.basis_reason) : "不以现货观测替代 GC 期货结构坐标。";
  return (
    <section className="cme-e1-coordinate-context" aria-label="CME与现货坐标分离说明">
      <div>
        <div className="cme-e1-coord-head">
          <span>GC 期货报告锚点</span>
          <strong className="fa-num">{numberText(prices.report_p0, 1)} <small>点</small></strong>
        </div>
        <p>{reportSourceText}</p>
      </div>
      <div>
        <div className="cme-e1-coord-head">
          <span>XAUUSD 现货观测</span>
          <strong className="fa-num">{numberText(prices.live_p0, 1)} <small>点</small></strong>
        </div>
        <p>记录时：{coordinateLabel(prices.live_coordinate_space)} · {prices.live_price_status === "fresh" ? "新鲜" : prices.live_price_status === "stale" ? "陈旧" : prices.live_price_status === "future" ? "时间异常" : "不可用"}</p>
      </div>
      <div>
        <div className="cme-e1-coord-head">
          <span>记录时基差关系</span>
          <strong>{basisLabel}</strong>
        </div>
        <p>{basisReasonText}</p>
      </div>
    </section>
  );
}

function RefreshNotice({ isRefreshing, error }: Pick<CMEOptionsEvidenceChartsProps, "isRefreshing" | "error">) {
  if (!isRefreshing && !error) return null;
  return (
    <div className={`cme-e1-refresh-notice${error ? " is-error" : ""}`} role="status">
      <strong>{isRefreshing ? "正在刷新 CME 决策结果" : "CME 决策刷新失败"}</strong>
      <span>{isRefreshing ? "图表仍显示上次结果，新的读数到了再替换。" : `${error?.message ?? "读取失败"}；图表仍显示上次结果，可以重试。`}</span>
    </div>
  );
}

export function CMEOptionsEvidenceCharts({ decision, isRefreshing = false, error = null }: CMEOptionsEvidenceChartsProps) {
  const isObservationPreview = Boolean(
    decision.meta.observation_only
    && decision.gamma_profile.price_grid.length === 0
    && decision.key_levels.length === 0,
  );
  return (
    <section className="cme-e1-evidence" aria-label="CME期权结构证据图表">
      <RefreshNotice isRefreshing={isRefreshing} error={error} />
      <CoordinateContext decision={decision} />
      <div className="cme-e1-chart-grid">
        <OiDistributionChart decision={decision} isRefreshing={isRefreshing} />
        <DeltaOiChart decision={decision} isRefreshing={isRefreshing} />
        {!isObservationPreview ? <GammaProfileChart decision={decision} isRefreshing={isRefreshing} /> : null}
        {!isObservationPreview ? <KeyLevelsChart decision={decision} isRefreshing={isRefreshing} /> : null}
      </div>
      {isObservationPreview ? (
        <p className="cme-e1-evidence-note">预览观测公告暂不含模型 GEX 曲线与关键结构位，终版交易日发布后展示完整四图；完整期权链与分期限持仓保留在下方及专业视图。</p>
      ) : null}
    </section>
  );
}
