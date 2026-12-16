import { useMemo, useRef, useState } from "react";
import { AnalysisChartEmpty, AnalysisChartFrame } from "@/components/charts/AnalysisChart";
import { FATabBar } from "@/components/shared/FATabBar";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type { StudyReading } from "@/hooks/useGoldOrderflowStudy";
import { GoldOrderflowMatrix, flowClock } from "./GoldOrderflowMatrix";
import { GoldOrderflowTimeChart } from "./GoldOrderflowTimeChart";
import "@/styles/gold-orderflow-visuals.css";

const periods = [{ value: "15", label: "15 分钟" }, { value: "30", label: "30 分钟" }, { value: "60", label: "60 分钟" }];
const beijing = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const price = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 3 });
const stateLabel: Record<string, string> = { current: "完整窗口", partial: "部分覆盖", stale: "历史窗口", ended: "研究已结束", waiting: "等待完整窗口", missing: "缺少记录" };
const shortTime = (iso: string | null) => {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? flowClock(ms / 1000) : "—";
};

function VenueBalance({ data, market, select }: { data: StudyReading; market: string; select: (id: string) => void }) {
  return <div className="flow-balances" role="group" aria-label="五市场净主动成交占比">
    <div className="flow-balance-axis" aria-hidden="true"><span>净卖</span><span>0</span><span>净买</span></div>
    {data.markets.map((row, i) => {
      const fraction = row.net_fraction;
      const value = fraction == null ? (row.trades === 0 ? "无成交" : "缺测") :
        `${fraction > 0 ? "+" : fraction < 0 ? "−" : ""}${fraction !== 0 && Math.abs(fraction)*100 < .1 ? "<0.1" : (Math.abs(fraction) * 100).toLocaleString("zh-CN", { maximumFractionDigits: 1 })}%`;
      return <button type="button" key={row.market} onClick={() => select(row.market)} aria-pressed={row.market === market}
        className={`flow-balance-row${i && data.markets[i-1].group !== row.group ? " group-start" : ""}`} aria-label={`${row.name}，净主动成交占比 ${value}，在主图查看`}>
        <span className="flow-balance-name"><strong>{row.name}</strong><small>{row.trades == null ? row.reason : `${row.group === "spot" ? "现货" : "永续"} · ${row.trades.toLocaleString()} 条`}</small></span>
        <span className={`flow-balance-track${fraction == null ? row.trades === 0 ? " is-quiet" : " is-missing" : ""}`} aria-hidden="true">
          {fraction != null && <span className={fraction >= 0 ? "net-buy" : "net-sell"}
            style={{ width: `${Math.min(1, Math.abs(fraction)) * 50}%`, ...(fraction >= 0 ? { left: "50%" } : { right: "50%" }) }} />}
        </span>
        <b>{value}</b>
      </button>;
    })}
  </div>;
}

export function GoldOrderflowVisualDesk({ data, retained }: { data: StudyReading; retained: boolean }) {
  const [period, setPeriod] = useState("30");
  const [market, setMarket] = useState("binance_xauusdt");
  const [pinned, setPinned] = useState<number | null>(null);
  const desk = useRef<HTMLDivElement>(null);
  const history = useMemo(() => {
    const size = Number(period);
    const rawTimes = data.history?.times ?? [];
    const start = Math.max(0, rawTimes.length - size);
    return {
      times: rawTimes.slice(start),
      venues: data.history?.venues.map(v => ({ ...v, points: v.points.slice(start, rawTimes.length) })) ?? [],
    };
  }, [data.history, period]);
  const venue = history.venues.find(v => v.market === market) ?? history.venues[0];
  const { times } = history;
  const last = times.length - 1;
  const active = pinned !== null && times.includes(pinned) ? pinned : null;
  const index = active === null ? last : times.indexOf(active);
  const point = venue?.points[index];
  const selected = data.markets.find(v => v.market === venue?.market);
  const periodLabel = times.length ? `${flowClock(times[0])}–${flowClock(times[last])}（${times.length} 个分钟收盘）` : "等待分钟收盘";
  const endMs = data.window_end_utc ? Date.parse(data.window_end_utc) : NaN;
  const stamp = Number.isFinite(endMs) ? `${beijing.format(new Date(endMs))} 北京时间` : "尚无完整收盘";
  const currentWindow = `${shortTime(data.window_start_utc)}–${shortTime(data.window_end_utc)}`;
  const state = retained ? "上次读取的窗口" : stateLabel[data.state] ?? "状态待核验";
  const degraded = retained || data.state !== "current";

  function select(id: string, time: number | null = null) { setMarket(id); setPinned(time); }
  function revealChart() {
    desk.current?.scrollIntoView({ block: "start" });
    const target = desk.current?.querySelector<HTMLElement>(".gold-orderflow-plot-host") ?? desk.current?.querySelector<HTMLSelectElement>(".flow-venue-select select");
    target?.focus({ preventScroll: true });
  }
  return <>
    <div ref={desk} className="flow-desk-grid">
      <AnalysisChartFrame title="价格与主动成交" className="flow-price-frame" subtitle="收盘中间价与成交量差共用分钟时间轴。"
        status={<FATabBar tabs={periods} value={period} onChange={setPeriod} ariaLabel="图表时间范围" />}
        controls={venue && <div className="flow-instrument-line">
          <label className="flow-venue-select">市场<select value={venue.market} onChange={e => select(e.target.value)}>
            {["spot","linear_perpetual"].map(g => <optgroup key={g} label={g === "spot" ? "代币现货" : "永续合约"}>
              {history.venues.filter(v => v.group === g).map(v => <option key={v.market} value={v.market}>{v.name} · {v.symbol}</option>)}
            </optgroup>)}
          </select></label>
          <div className="flow-quote"><span>{active !== null ? "选中" : "最近收盘"} · {index >= 0 ? flowClock(times[index]) : "—"}</span>
            <strong>{point?.mid == null ? "—" : price.format(point.mid)} <small>{venue.quote}</small></strong></div>
        </div>}
        summary={selected?.chart_note}
        legend={venue && times.length ? [
          { label: "收盘中间价", color: "var(--chart-gold)" },
          { label: "+ 净主动买入", color: "var(--market-up)" }, { label: "− 净主动卖出", color: "var(--market-down)" },
        ] : undefined}
        source={venue ? `${venue.name} · ${venue.symbol}` : "研究分钟记录"} unit={venue ? `价格 ${venue.quote} · 成交差 ${venue.base}` : "随市场"}
        comparisonWindow={periodLabel} observedAt={stamp}>
        {venue && times.length > 0 && venue.points.some(p => p?.mid != null || p?.delta != null)
          ? <GoldOrderflowTimeChart times={times} venue={venue} activeTime={active} onInspect={setPinned} />
          : <AnalysisChartEmpty message="此市场在所选时段没有可绘制的完整分钟。可切换市场或扩大时间范围。" />}
      </AnalysisChartFrame>
      <AnalysisChartFrame title="五分钟买卖压力" className="flow-verdict-frame"
        status={<FAStatusPill tone={degraded ? "warn" : "neutral"} dot={false}>{state}</FAStatusPill>}
        summary={<><strong role="heading" aria-level={3} id="orderflow-conclusion">{data.headline}</strong>
          <span>{data.meaning}</span>{data.reference && <span className="flow-reference-reading">{data.reference.detail}</span>}</>}
        condition={data.state === "ended" ? undefined : data.watch}
        source="各场所主动成交" unit="净主动量 / 本场所总成交量（%）" comparisonWindow={currentWindow} observedAt={stamp}>
        {data.markets.length ? <VenueBalance data={data} market={venue?.market ?? market} select={select} /> :
          <AnalysisChartEmpty message="尚无可核实的五分钟买卖窗口。" />}
      </AnalysisChartFrame>
    </div>
    {venue && <GoldOrderflowMatrix history={history} market={venue.market} activeTime={active}
      onSelect={(id, time) => select(id, time)} onReveal={revealChart} />}
  </>;
}
