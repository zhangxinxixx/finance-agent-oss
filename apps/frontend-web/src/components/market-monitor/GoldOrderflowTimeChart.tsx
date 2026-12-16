import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { scaleLinear } from "@/components/charts/AnalysisChart";
import type { FlowHistoryVenue, FlowMinutePoint } from "@/hooks/useGoldOrderflowStudy";
import "./gold-orderflow-plot.css";

export const GOLD_ORDERFLOW_PLOT_HEIGHT = 276;
const MINUTE_SECONDS = 60;
const RECENT_SPAN_SECONDS = 4 * MINUTE_SECONDS;
const LEFT = 86;
const RIGHT = 14;
const PRICE_TOP = 32;
const PRICE_HEIGHT = 140;
const DELTA_TOP = 188;
const DELTA_HEIGHT = 64;
const AXIS_LABEL_Y = 268;

const clock = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const dayKey = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});
const stamp = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const priceFormat = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 3 });
const quantityFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 8 });

export type FlowPrintKind = "missing" | "quiet" | "zero" | "positive" | "negative";
export interface FlowPrint {
  kind: FlowPrintKind;
  delta: number | null;
}
export interface MidLink { index: number; time: number; mid: number }
type KeyAction = { type: "none" } | { type: "clear" } | { type: "inspect"; index: number };

const finite = (value: number | null | undefined): value is number => typeof value === "number" && Number.isFinite(value);
const useBoxEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;
const px = (value: number) => Math.round(value * 10) / 10;
const pointAt = (points: readonly (FlowMinutePoint | null)[], index: number) => points[index] ?? null;

/** A stored zero with no prints is 无成交. A zero after prints is an actual zero. */
export function classifyFlowPrint(point: FlowMinutePoint | null): FlowPrint {
  if (!point || point.state === "unavailable") return { kind: "missing", delta: null };
  const noTrade = point.state === "quiet" || point.trades === 0;
  const delta = finite(point.delta) ? point.delta : null;
  if (delta == null) return { kind: noTrade ? "quiet" : "missing", delta: null };
  if (delta === 0) return { kind: noTrade ? "quiet" : "zero", delta: 0 };
  return { kind: delta > 0 ? "positive" : "negative", delta };
}

export function formatSignedQuantity(value: number): string {
  if (value === 0) return "0";
  const body = quantityFormat.format(Math.abs(value));
  return `${value < 0 ? "−" : "+"}${body}`;
}

export function formatBeijingClock(epochSeconds: number): string {
  if (!finite(epochSeconds)) return "时间缺失";
  return clock.format(epochSeconds * 1000);
}

function formatBeijingStamp(epochSeconds: number): string {
  if (!finite(epochSeconds)) return "时间缺失";
  return `${stamp.format(epochSeconds * 1000)} 北京时间`;
}

function quantityText(label: string, point: FlowMinutePoint | null, key: "buy" | "sell", base: string): string {
  if (!point || point.state === "unavailable") return `${label} 缺失`;
  const noTrade = point.state === "quiet" || point.trades === 0;
  const value = point[key];
  if (!finite(value)) return `${label} ${noTrade ? "无成交" : "缺失"}`;
  if (value === 0) return `${label} ${noTrade ? "无成交" : "0"}`;
  return `${label} ${quantityFormat.format(value)} ${base}`;
}

function tradesText(point: FlowMinutePoint | null): string {
  if (!point || point.state === "unavailable") return "成交 缺失";
  if (point.state === "quiet" && !finite(point.trades)) return "成交 无成交";
  if (!finite(point.trades)) return "成交 缺失";
  return `成交 ${quantityFormat.format(point.trades)} 条`;
}

function deltaText(print: FlowPrint, base: string): string {
  if (print.kind === "missing") return "Delta 缺失";
  if (print.kind === "quiet") return "Delta 无成交";
  if (print.kind === "zero" || print.delta == null) return `Delta 0 ${base}`;
  return `Delta ${formatSignedQuantity(print.delta)} ${base}`;
}

export function formatOrderflowReadout(venue: Pick<FlowHistoryVenue, "name" | "symbol" | "base" | "quote">, time: number, point: FlowMinutePoint | null): string {
  const mid = point && finite(point.mid) ? `中间价 ${priceFormat.format(point.mid)} ${venue.quote}` : "中间价 缺失";
  const print = classifyFlowPrint(point);
  return [
    `${formatBeijingStamp(time)} · ${venue.name} · ${venue.symbol}`,
    [mid, deltaText(print, venue.base), quantityText("主动买", point, "buy", venue.base), quantityText("主动卖", point, "sell", venue.base), tradesText(point)].join(" · "),
  ].join("\n");
}

/** Null segment or a clock gap breaks the line: continuity was not supplied. */
export function linkMidRuns(times: readonly number[], points: readonly (Pick<FlowMinutePoint, "mid" | "segment"> | null)[]): MidLink[][] {
  const runs: MidLink[][] = [];
  let run: MidLink[] = [];
  const flush = () => {
    if (run.length > 0) runs.push(run);
    run = [];
  };
  for (let index = 0; index < times.length; index += 1) {
    const time = times[index];
    const point = points[index] ?? null;
    const mid = point?.mid;
    if (!finite(time) || !finite(mid)) {
      flush();
      continue;
    }
    const previous = run[run.length - 1];
    if (previous) {
      const previousPoint = points[previous.index] ?? null;
      const segment = point?.segment ?? null;
      const previousSegment = previousPoint?.segment ?? null;
      const broken = time - previous.time !== MINUTE_SECONDS || segment == null || previousSegment == null || segment !== previousSegment;
      if (broken) flush();
    }
    run.push({ index, time, mid });
  }
  flush();
  return runs;
}

/** Last five minute closes, clamped to timestamps that are actually in the series. */
export function recentFiveMinuteSpan(times: readonly number[]): { start: number; end: number } | null {
  let first = -1;
  let last = -1;
  for (let index = 0; index < times.length; index += 1) {
    if (!finite(times[index])) continue;
    if (first < 0) first = index;
    last = index;
  }
  if (first < 0 || last <= first) return null;
  const cutoff = times[last] - RECENT_SPAN_SECONDS;
  if (times[first] >= cutoff) return null;
  let start = last;
  for (let index = first; index <= last; index += 1) {
    if (finite(times[index]) && times[index] >= cutoff) {
      start = index;
      break;
    }
  }
  return start < last ? { start, end: last } : null;
}

export function reduceOrderflowKey(key: string, activeIndex: number, count: number): KeyAction {
  if (count <= 0) return { type: "none" };
  if (key === "Escape") return { type: "clear" };
  if (key === "Home") return { type: "inspect", index: 0 };
  if (key === "End") return { type: "inspect", index: count - 1 };
  if (key === "Enter" || key === " ") return { type: "inspect", index: activeIndex >= 0 ? activeIndex : count - 1 };
  if (key !== "ArrowLeft" && key !== "ArrowRight") return { type: "none" };
  if (activeIndex < 0) return { type: "inspect", index: key === "ArrowLeft" ? Math.max(0, count - 2) : count - 1 };
  const step = key === "ArrowRight" ? 1 : -1;
  return { type: "inspect", index: Math.max(0, Math.min(count - 1, activeIndex + step)) };
}

export function nextPinnedTime(activeTime: number | null, time: number): number | null {
  return activeTime === time ? null : time;
}

export function orderflowFrame(width: number) {
  const plotRight = Math.max(LEFT + 40, width - RIGHT);
  return { width, plotLeft: LEFT, plotRight, priceTop: PRICE_TOP, priceBottom: PRICE_TOP + PRICE_HEIGHT, deltaTop: DELTA_TOP, deltaBottom: DELTA_TOP + DELTA_HEIGHT };
}

function slotX(index: number, count: number, plotLeft: number, plotRight: number) {
  const width = plotRight - plotLeft;
  return plotLeft + (index + 0.5) * (width / Math.max(count, 1));
}

function niceStep(minimum: number) {
  const decade = 10 ** Math.floor(Math.log10(minimum));
  return ([1, 2, 5, 10].find(step => step * decade >= minimum) ?? 10) * decade;
}

function priceScale(values: number[]): { domain: [number, number]; ticks: number[] } | null {
  if (!values.length) return null;
  const low = Math.min(...values), high = Math.max(...values);
  // Tick spacing is display-only. Hover and the headline quote retain source precision.
  const step = niceStep(Math.max((high - low) / 4, high === low ? .01 : .001));
  const begin = Math.floor(low / step) - (low === high ? 1 : 0);
  const end = Math.ceil(high / step) + (low === high ? 1 : 0);
  return { domain: [begin * step, end * step], ticks: Array.from({ length: end - begin + 1 }, (_, i) => (begin + i) * step) };
}

function deltaDomain(values: number[]): [number, number] {
  const peak = values.reduce((max, value) => Math.max(max, Math.abs(value)), 0);
  const limit = peak > 0 ? 2 * niceStep(peak / 2) : 1;
  return [-limit, limit];
}

function tickIndexes(count: number, plotWidth: number, withDate: boolean): number[] {
  if (count <= 0) return [];
  if (count === 1) return [0];
  const target = Math.max(2, Math.floor(plotWidth / (withDate ? 105 : 84)));
  const step = Math.max(1, Math.ceil((count - 1) / (target - 1)));
  const indexes: number[] = [];
  for (let index = 0; index < count; index += step) indexes.push(index);
  if (indexes[indexes.length - 1] !== count - 1) indexes.push(count - 1);
  if (indexes.length > 2 && (count - 1 - indexes[indexes.length - 2]) * (plotWidth / count) < (withDate ? 84 : 52)) indexes.splice(indexes.length - 2, 1);
  return indexes;
}

function axisLabel(epoch: number, showDay: boolean): string {
  if (!showDay) return formatBeijingClock(epoch);
  return stamp.format(epoch * 1000);
}

export interface GoldOrderflowTimeChartProps {
  times: number[];
  venue: FlowHistoryVenue;
  activeTime: number | null;
  onInspect: (time: number | null) => void;
}

export function GoldOrderflowTimeChart({ times, venue, activeTime, onInspect }: GoldOrderflowTimeChartProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(960);
  const [previewIndex, setPreviewIndex] = useState<number | null>(null);
  useBoxEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const apply = (next: number) => {
      const rounded = Math.round(next);
      if (rounded >= 160) setWidth(current => (current === rounded ? current : rounded));
    };
    apply(host.clientWidth);
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(entries => apply(entries[0]?.contentRect.width ?? 0));
    observer.observe(host);
    return () => observer.disconnect();
  }, []);

  if (times.length === 0) {
    return <div className="gold-orderflow-plot-host is-empty" role="status">这一窗口没有分钟。</div>;
  }

  const points = venue.points ?? [];
  const frame = orderflowFrame(width);
  const activeIndex = times.indexOf(activeTime ?? Number.NaN);
  const shownIndex = previewIndex ?? (activeIndex >= 0 ? activeIndex : null);
  const readout = shownIndex != null && finite(times[shownIndex])
    ? formatOrderflowReadout(venue, times[shownIndex], pointAt(points, shownIndex))
    : "";
  const runs = linkMidRuns(times, points);
  const recent = recentFiveMinuteSpan(times);
  const mids = runs.flatMap(run => run.map(item => item.mid));
  const latestMid = points[times.length - 1]?.mid;
  const deltas = times.flatMap((_, index) => {
    const print = classifyFlowPrint(pointAt(points, index));
    return print.kind === "positive" || print.kind === "negative" ? [print.delta ?? 0] : [];
  });
  const midScale = priceScale(mids);
  const flowDomain = deltaDomain(deltas);
  const yMid = (value: number) => scaleLinear(value, midScale?.domain ?? [0, 1], [frame.priceBottom, frame.priceTop]);
  const yFlow = (value: number) => scaleLinear(value, flowDomain, [frame.deltaBottom, frame.deltaTop]);
  const zeroY = yFlow(0);
  const showDay = new Set(times.filter(finite).map(time => dayKey.format(time * 1000))).size > 1;
  const labels = tickIndexes(times.length, frame.plotRight - frame.plotLeft, showDay);
  const slot = (frame.plotRight - frame.plotLeft) / times.length;
  const barWidth = Math.max(1, Math.min(14, slot * 0.62));

  function inspectIndex(index: number) {
    const time = times[index];
    if (finite(time)) onInspect(time);
  }
  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const action = reduceOrderflowKey(event.key, activeIndex, times.length);
    if (action.type === "none") return;
    event.preventDefault();
    setPreviewIndex(null);
    if (action.type === "clear") onInspect(null);
    if (action.type === "inspect") inspectIndex(action.index);
  }

  const recentX = recent ? { x: frame.plotLeft + recent.start * slot, width: (recent.end - recent.start + 1) * slot } : null;
  return <div
    ref={hostRef}
    className="gold-orderflow-plot-host"
    tabIndex={0}
    role="group"
    aria-label={`${venue.name} ${venue.symbol} 中间价与主动成交差。方向键选择分钟，回车确认，Escape 取消选择。`}
    onKeyDown={onKeyDown}
    onPointerDown={() => hostRef.current?.focus()}
    onMouseLeave={() => setPreviewIndex(null)}
  >
    <p className="gold-orderflow-readout" aria-live="polite" data-readout="true">{readout}</p>
    <svg className="gold-orderflow-plot" width={width} height={GOLD_ORDERFLOW_PLOT_HEIGHT} viewBox={`0 0 ${width} ${GOLD_ORDERFLOW_PLOT_HEIGHT}`} role="img" aria-hidden="true">
      {recentX && <rect className="gold-orderflow-recent" data-recent-from={times[recent!.start]} data-recent-to={times[recent!.end]} x={px(recentX.x)} y={PRICE_TOP} width={px(recentX.width)} height={DELTA_TOP + DELTA_HEIGHT - PRICE_TOP} />}
      <g data-panel="mid">
        <text className="gold-orderflow-unit" data-axis="quote" x={LEFT - 8} y={16} textAnchor="end">{venue.quote}</text>
        {midScale?.ticks.map(value => {
          const y = yMid(value);
          return <g key={value}>
            <line className="gold-orderflow-grid" x1={LEFT} x2={frame.plotRight} y1={px(y)} y2={px(y)} />
            <text x={LEFT - 8} y={px(y)} textAnchor="end" dominantBaseline="middle">{priceFormat.format(value)}</text>
          </g>;
        })}
        {runs.map(run => {
          if (run.length < 2) return null;
          const d = run.map((item, order) => `${order === 0 ? "M" : "L"}${px(slotX(item.index, times.length, frame.plotLeft, frame.plotRight))} ${px(yMid(item.mid))}`).join("");
          return <path key={run[0].index} className="gold-orderflow-mid" d={d} data-run={run.map(item => item.index).join("-")} />;
        })}
        {runs.flatMap(run => (run.length === 1 ? run : [])).map(item => (
          <circle key={item.index} className="gold-orderflow-mid-point" data-isolated="true" cx={px(slotX(item.index, times.length, frame.plotLeft, frame.plotRight))} cy={px(yMid(item.mid))} r="4" />
        ))}
        {runs.length > 0 && runs[runs.length - 1].length > 1 && finite(latestMid) &&
          <circle className="gold-orderflow-mid-point" data-last-quote="true" cx={px(slotX(times.length - 1, times.length, frame.plotLeft, frame.plotRight))}
            cy={px(yMid(latestMid))} r="3" />}
        {!midScale && <text x={LEFT + 6} y={PRICE_TOP + PRICE_HEIGHT / 2}>此窗口缺少可核实的中间价</text>}
      </g>
      <g data-panel="delta">
        <text className="gold-orderflow-unit" data-axis="base" x={4} y={px(zeroY)} textAnchor="start" dominantBaseline="middle">{venue.base}</text>
        {(deltas.length ? [-1, 0, 1] : [0]).map(step => {
          const value = flowDomain[1] * step;
          const y = yFlow(value);
          return <g key={step}>
            {step !== 0 && <line className="gold-orderflow-grid" x1={LEFT} x2={frame.plotRight} y1={px(y)} y2={px(y)} />}
            <text x={LEFT - 8} y={px(y)} textAnchor="end" dominantBaseline="middle">{formatSignedQuantity(value)}</text>
          </g>;
        })}
        <line className="gold-orderflow-zero" data-zero="true" x1={LEFT} x2={frame.plotRight} y1={px(zeroY)} y2={px(zeroY)} />
        {times.map((time, index) => {
          const print = classifyFlowPrint(pointAt(points, index));
          const x = slotX(index, times.length, frame.plotLeft, frame.plotRight);
          if ((print.kind === "positive" || print.kind === "negative") && print.delta != null) {
            const yValue = yFlow(print.delta);
            const height = Math.max(1, Math.abs(yValue - zeroY));
            const y = print.kind === "positive" ? zeroY - height : zeroY;
            return <rect key={time} className={print.kind === "positive" ? "gold-orderflow-delta-up" : "gold-orderflow-delta-down"} data-print={print.kind} data-y={px(y)} data-zero-y={px(zeroY)} x={px(x - barWidth / 2)} y={px(y)} width={px(barWidth)} height={px(height)} />;
          }
          if (print.kind === "zero") {
            return <path key={time} className="gold-orderflow-zero-mark" data-print="zero" d={`M${px(x - 5)} ${px(zeroY)} H${px(x + 5)}`} />;
          }
          if (print.kind === "quiet") return <circle key={time} className="gold-orderflow-quiet" data-print="quiet" cx={px(x)} cy={px(zeroY)} r="3.5" />;
          return null;
        })}
      </g>
      {recentX && recentX.width >= 72 && <text className="gold-orderflow-recent-label" data-recent-label="近5分钟" x={px(recentX.x + recentX.width - 4)} y={DELTA_TOP - 4} textAnchor="end">近5分钟</text>}
      <line className="gold-orderflow-axis" data-axis="time" x1={LEFT} x2={frame.plotRight} y1={DELTA_TOP + DELTA_HEIGHT} y2={DELTA_TOP + DELTA_HEIGHT} />
      {labels.map(index => <text key={times[index]} x={px(slotX(index, times.length, frame.plotLeft, frame.plotRight))} y={AXIS_LABEL_Y}
        textAnchor={index === 0 ? "start" : index === times.length - 1 ? "end" : "middle"}>{axisLabel(times[index], showDay)}</text>)}
      {activeIndex >= 0 && <line className="gold-orderflow-active" x1={px(slotX(activeIndex, times.length, frame.plotLeft, frame.plotRight))} x2={px(slotX(activeIndex, times.length, frame.plotLeft, frame.plotRight))} y1={PRICE_TOP} y2={DELTA_TOP + DELTA_HEIGHT} />}
      {times.map((time, index) => {
        const print = classifyFlowPrint(pointAt(points, index));
        const x = frame.plotLeft + index * slot;
        return <rect key={`hit-${time}`} className={`gold-orderflow-hit${previewIndex === index ? " gold-orderflow-hover" : ""}`} data-time={time} data-print={print.kind} data-active={index === activeIndex ? "true" : "false"} x={px(x)} y={PRICE_TOP} width={px(Math.max(slot, 1))} height={GOLD_ORDERFLOW_PLOT_HEIGHT - PRICE_TOP} fill="transparent"
          onMouseEnter={() => setPreviewIndex(index)}
          onClick={() => onInspect(finite(time) ? nextPinnedTime(activeTime, time) : null)} />;
      })}
    </svg>
  </div>;
}
