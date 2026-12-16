import { createContext, useCallback, useContext, useEffect, useId, useMemo, useState, type ReactNode } from "react";
import "./analysis-chart.css";

type ChartHint = { id: string; label: string };
const ChartInteraction = createContext<{
  tooltipId: string;
  active: ChartHint | null;
  show: (hint: ChartHint) => void;
  hide: (id: string) => void;
} | null>(null);

export interface AnalysisChartFrameProps {
  title: string;
  subtitle?: ReactNode;
  status?: ReactNode;
  controls?: ReactNode;
  children: ReactNode;
  legend?: ReadonlyArray<{ label: string; color: string }>;
  summary?: ReactNode;
  condition?: ReactNode;
  source?: ReactNode;
  observedAt?: ReactNode;
  unit?: ReactNode;
  comparisonWindow?: ReactNode;
  detail?: ReactNode;
  className?: string;
  compact?: boolean;
}

function contextValue(value: ReactNode): ReactNode {
  if (value === null || value === undefined) return "未提供";
  if (typeof value === "string" && value.trim() === "") return "未提供";
  return value;
}

/** Shared presentation only. Business conclusions and eligibility are supplied by callers. */
export function AnalysisChartFrame({
  title, subtitle, status, controls, children, legend, summary, condition,
  source, observedAt, unit, comparisonWindow, detail, className = "", compact = false,
}: AnalysisChartFrameProps) {
  const titleId = useId();
  const tooltipId = useId();
  const [active, setActive] = useState<ChartHint | null>(null);
  const show = useCallback((hint: ChartHint) => setActive(hint), []);
  const hide = useCallback((id: string) => {
    setActive(previous => previous?.id === id ? null : previous);
  }, []);
  const interaction = useMemo(() => ({
    tooltipId, active, show, hide,
  }), [tooltipId, active, show, hide]);
  return (
    <section className={`analysis-chart-frame${compact ? " is-compact" : ""} ${className}`} aria-labelledby={titleId}>
      <header className="analysis-chart-header">
        <div><h2 id={titleId}>{title}</h2>{subtitle && <p className="analysis-chart-caption">{subtitle}</p>}</div>
        {status && <div className="analysis-chart-status">{status}</div>}
      </header>
      {controls && <div className="analysis-chart-controls">{controls}</div>}
      <ChartInteraction.Provider value={interaction}>
        <div className="analysis-chart-content">
          {children}
          {active && <div id={tooltipId} role="tooltip" className="analysis-chart-tooltip">{active.label}</div>}
        </div>
      </ChartInteraction.Provider>
      {legend && legend.length > 0 && <ul className="analysis-chart-legend" aria-label={`${title}图例`}>
        {legend.map(item => <li key={item.label}><span style={{ backgroundColor: item.color }} aria-hidden="true" />{item.label}</li>)}
      </ul>}
      {(summary || condition) && <div className="analysis-chart-conclusion">
        {summary && <p>{summary}</p>}
        {condition && <p className="analysis-chart-condition">改判条件：{condition}</p>}
      </div>}
      <footer className="analysis-chart-footer">
        <dl className="analysis-chart-context" aria-label={`${title}图表上下文`}>
          <div><dt>单位</dt><dd>{contextValue(unit)}</dd></div>
          <div><dt>比较窗口</dt><dd>{contextValue(comparisonWindow)}</dd></div>
          <div><dt>来源</dt><dd>{contextValue(source)}</dd></div>
          <div><dt>时间上下文</dt><dd>{contextValue(observedAt)}</dd></div>
        </dl>
        {detail}
      </footer>
    </section>
  );
}

export function AnalysisChartEmpty({ message, onRetry, action }: {
  message: ReactNode; onRetry?: () => void; action?: ReactNode;
}) {
  return <div className="analysis-chart-empty" role="status">
    <p>{message}</p>
    {(onRetry || action) && <div>
      {onRetry && <button type="button" onClick={onRetry}>重新读取</button>}
      {action}
    </div>}
  </div>;
}

/** SVG data marks expose identical evidence on hover, keyboard focus and click. */
export function ChartPoint({ label, children, onInspect }: {
  label: string; children: ReactNode; onInspect?: () => void;
}) {
  const id = useId();
  const interaction = useContext(ChartInteraction);
  const contextShow = interaction?.show;
  const contextHide = interaction?.hide;
  const show = useCallback(() => contextShow?.({ id, label }), [contextShow, id, label]);
  const hide = useCallback(() => contextHide?.(id), [contextHide, id]);
  useEffect(() => {
    if (interaction?.active?.id === id && interaction.active.label !== label) {
      contextShow?.({ id, label });
    }
  }, [contextShow, id, interaction?.active?.id, interaction?.active?.label, label]);
  useEffect(() => () => contextHide?.(id), [contextHide, id]);
  return <g className="analysis-chart-point" role="button" tabIndex={0} aria-label={label}
    aria-describedby={interaction?.active?.id === id ? interaction.tooltipId : undefined}
    onMouseEnter={show} onMouseLeave={event => {
      if (document.activeElement !== event.currentTarget) hide();
    }}
    onFocus={show} onBlur={hide} onClick={() => { show(); onInspect?.(); }}
    onKeyDown={event => {
      if (event.key === "Escape") { event.preventDefault(); hide(); }
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault(); show(); onInspect?.();
      }
    }}>
    <title>{label}</title>{children}
  </g>;
}

/** Axis extents are visual scaling, never financial values or inferred observations. */
export function visualDomain(values: ReadonlyArray<number | null | undefined>, includeZero = false): [number, number] {
  const finite = values.filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  if (includeZero) finite.push(0);
  if (finite.length === 0) return [0, 1];
  const low = Math.min(...finite);
  const high = Math.max(...finite);
  if (low === high) {
    const padding = Math.max(Math.abs(low) * 0.05, 1);
    return includeZero ? [Math.min(0, low - padding), high + padding] : [low - padding, high + padding];
  }
  return [low, high];
}

export function scaleLinear(value: number, domain: readonly [number, number], range: readonly [number, number]): number {
  const width = domain[1] - domain[0];
  if (width === 0) return (range[0] + range[1]) / 2;
  return range[0] + (value - domain[0]) / width * (range[1] - range[0]);
}

export type PairedChartPoint = Readonly<{ index: number; x: number; y: number }>;

/** Preserve parallel-array identity and split visual paths at missing or excluded indices. */
export function pairedFiniteSegments(
  xValues: ReadonlyArray<number | null | undefined>,
  yValues: ReadonlyArray<number | null | undefined>,
  include: (point: PairedChartPoint) => boolean = () => true,
): PairedChartPoint[][] {
  if (xValues.length !== yValues.length) return [];
  const segments: PairedChartPoint[][] = [];
  let current: PairedChartPoint[] = [];
  const flush = () => {
    if (current.length > 0) segments.push(current);
    current = [];
  };
  for (let index = 0; index < xValues.length; index += 1) {
    const x = xValues[index];
    const y = yValues[index];
    if (typeof x !== "number" || !Number.isFinite(x) || typeof y !== "number" || !Number.isFinite(y)) {
      flush();
      continue;
    }
    const point = { index, x, y };
    if (!include(point)) {
      flush();
      continue;
    }
    current.push(point);
  }
  flush();
  return segments;
}
