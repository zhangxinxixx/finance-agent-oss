import { useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { AnalysisChartFrame } from "@/components/charts/AnalysisChart";
import { FATabBar } from "@/components/shared/FATabBar";
import type { FlowHistory, FlowHistoryVenue, FlowMinutePoint } from "@/hooks/useGoldOrderflowStudy";

const clock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
export const flowClock = (epoch: number) =>
  typeof epoch === "number" && Number.isFinite(epoch) ? clock.format(epoch * 1000) : "—";

type Mode = "pressure" | "obi";
const tabs: { value: Mode; label: string }[] = [{ value: "pressure", label: "主动成交" }, { value: "obi", label: "盘口失衡" }];
const qty = (value: number | null) => value == null ? "—" : value.toLocaleString("zh-CN", { maximumFractionDigits: 8 });

function cell(point: FlowMinutePoint | null, mode: Mode) {
  if (mode === "pressure" && point?.state === "quiet") return { kind: "quiet", mark: "·", label: "已观测，无成交", value: null };
  const value = point?.[mode];
  if (value == null) return { kind: "missing", mark: "", label: "缺少观测", value: null };
  if (value === 0 || (mode === "pressure" && point?.state === "balanced")) return { kind: "flat", mark: "0", label: "均衡", value: 0 };
  const buying = value > 0;
  return {
    kind: buying ? "buy" : "sell", mark: buying ? "+" : "−", value,
    label: (mode === "pressure" ? (buying ? "净买占比" : "净卖占比") : (buying ? "买方深度失衡占比" : "卖方深度失衡占比"))
      + " " + (Math.abs(value) * 100 < .1 ? "<0.1" : (Math.abs(value) * 100).toLocaleString("zh-CN", { maximumFractionDigits: 1 })) + "%",
  };
}

function pointText(venue: FlowHistoryVenue, time: number, point: FlowMinutePoint | null, mode: Mode) {
  const label = cell(point, mode).label;
  const prefix = `${venue.name} · ${flowClock(time)} · ${label}`;
  if (!point) return prefix;
  return `${prefix}　主动买 ${qty(point.buy)} / 卖 ${qty(point.sell)} ${venue.base}　成交记录 ${qty(point.trades)} 条`;
}

export function GoldOrderflowMatrix({ history, market, activeTime, onSelect, onReveal }: {
  history: FlowHistory; market: string; activeTime: number | null; onSelect: (market: string, time: number) => void;
  onReveal: () => void;
}) {
  const [mode, setMode] = useState<Mode>("pressure");
  const [hover, setHover] = useState<{ market: string; time: number } | null>(null);
  const grid = useRef<HTMLDivElement>(null);
  const { venues, times } = history;
  const finalIndex = times.length - 1;
  if (finalIndex < 0 || !venues.length) return null;
  const selectedTime = activeTime ?? times[finalIndex];
  const focused = hover && times.includes(hover.time) ? hover : { market, time: selectedTime };
  const inspected = venues.find(v => v.market === focused.market);
  const idx = times.indexOf(focused.time);
  const isFlow = mode === "pressure";

  function move(event: KeyboardEvent, r: number, c: number) {
    switch (event.key) {
      case "ArrowLeft": c--; break;
      case "ArrowRight": c++; break;
      case "ArrowUp": r--; break;
      case "ArrowDown": r++; break;
      case "Home": c = 0; break;
      case "End": c = finalIndex; break;
      default: return;
    }
    event.preventDefault();
    r = Math.max(0, Math.min(venues.length - 1, r));
    c = Math.max(0, Math.min(finalIndex, c));
    setHover(null);
    onSelect(venues[r].market, times[c]);
    grid.current?.querySelector<HTMLButtonElement>(`[data-cell="${r}-${c}"]`)?.focus();
  }

  return <AnalysisChartFrame title="交易所分时对照" className="flow-matrix-frame"
    subtitle="每格一分钟。点选格子切换主图的市场和时刻，方向键可逐格核对。"
    status={<FATabBar tabs={tabs} value={mode} onChange={setMode} ariaLabel="矩阵指标" />}
    unit={isFlow ? "净主动成交占该分钟成交量的比例" : "可见买卖深度差占总深度的比例"}
    comparisonWindow={`${times.length} 个分钟收盘`} source="Bitfinex、Coinbase、Kraken、Binance、Bybit"
    observedAt={`${flowClock(times[finalIndex])} 北京时间`}
    summary={isFlow ? "单笔成交也可能形成 100% 净买或净卖。选中格子可核对实际成交量和记录数。" : "各市场的可见订单簿档位不同。盘口颜色表示该场所的挂量，成交情况需切换到主动成交视图核对。"}>
    <div ref={grid} className="flow-matrix" style={{ "--flow-cols": times.length } as CSSProperties}
      aria-label={isFlow ? "五市场主动成交方向热图" : "五市场可见盘口失衡热图"} onMouseLeave={() => setHover(null)}>
      {venues.map((v, r) => <div className={`flow-matrix-row${r && venues[r-1].group !== v.group ? " group-start" : ""}`} key={v.market}>
        <div className="flow-matrix-name"><strong>{v.name}</strong><span>{v.group === "spot" ? "现货" : "永续"}</span></div>
        <div className="flow-cells">
          {times.map((time, i) => {
            const point = v.points[i]; const { kind, mark, value } = cell(point, mode);
            const selected = v.market === market && time === selectedTime;
            return <button type="button" key={time} className={`flow-cell is-${kind}`}
              style={value == null ? undefined : { "--cell-weight": `${Math.round(12 + Math.min(1, Math.abs(value)) * 46)}%` } as CSSProperties}
              aria-label={pointText(v, time, point, mode)} aria-pressed={selected} tabIndex={selected ? 0 : -1}
              data-cell={`${r}-${i}`} data-market={v.market} data-time={time}
              onMouseEnter={() => setHover({ market: v.market, time })} onFocus={() => setHover({ market: v.market, time })}
              onBlur={() => setHover(null)} onClick={() => onSelect(v.market, time)} onKeyDown={event => move(event, r, i)}>
              <span aria-hidden="true">{mark}</span>
            </button>;
          })}
        </div>
      </div>)}
      <div className="flow-matrix-ticks" aria-hidden="true">{[...new Set([0, Math.floor(finalIndex/2), finalIndex])].map(i =>
        <span key={i}>{flowClock(times[i])}</span>)}</div>
    </div>
    <div className="flow-scale-key" aria-label="矩阵图例">
      <span><i className="is-buy">+</i>{isFlow ? "买入占优" : "买盘较深"}</span>
      <span><i className="is-sell">−</i>{isFlow ? "卖出占优" : "卖盘较深"}</span>
      <span><i className="is-flat">0</i>均衡</span>
      {isFlow && <span><i className="is-quiet">·</i>无成交</span>}
      <span><i className="is-missing" />缺测</span><span>颜色越深，失衡占比越高</span>
    </div>
    {inspected && idx >= 0 && <div className="flow-cell-inspector"><p className="flow-cell-reading">{pointText(inspected, times[idx], inspected.points[idx], mode)}</p>
      <button type="button" onClick={onReveal}>返回主图</button></div>}
  </AnalysisChartFrame>;
}
