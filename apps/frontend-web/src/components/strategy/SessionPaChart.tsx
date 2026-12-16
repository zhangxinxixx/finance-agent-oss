import { useEffect, useRef, useState } from "react";
import "./session-pa.css";

import { periods, type Period, type Session, type Plan, type Candle } from "@/adapters/sessionStrategy";

function stamp(t: string | null) { return t ? t.slice(5, 16).replace("T", " ") : "缺收盘"; }
const paint = (key: string) => "var(--" + key + ")";

function Candles({ rows, plan, period }: { rows: Candle[]; plan?: Plan; period: Period }) {
  const svg = useRef<SVGSVGElement>(null);
  const [width, setWidth] = useState(680);
  const [selected, select] = useState<string>();
  useEffect(() => {
    const resize = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    resize.observe(svg.current!);
    return () => resize.disconnect();
  }, []);
  const index = rows.findIndex(r => r.t === selected);
  const active = index < 0 ? rows.length - 1 : index;
  const bar = rows[active];
  const marks = plan ? [
    { label: "TP2", price: Number(plan.tp2), color: paint("chart-emerald") },
    { label: "TP1", price: Number(plan.tp1), color: paint("chart-emerald") },
    { label: "入场", price: Number(plan.entry_low), color: paint("gold-accent") },
    { label: "止损", price: Number(plan.stop), color: paint("chart-rose") },
  ].sort((a, b) => b.price - a.price) : [];
  const levels = plan ? [...marks.map(m => m.price), Number(plan.entry_high)] : [];
  const low = Math.min(...levels, ...rows.map(r => r.l));
  const high = Math.max(...levels, ...rows.map(r => r.h));
  const left = 54, right = Math.max(left + 90, width - (plan ? 108 : 18));
  const dx = (right - left) / rows.length;
  const x = (i: number) => left + dx * (i + 0.5);
  const y = (price: number) => 16 + (high - price) * 222 / (high - low || 1);
  const labels: number[] = [];
  marks.forEach((m, i) => labels.push(Math.min(241 - 21 * (marks.length - 1 - i),
    Math.max(y(m.price), i ? labels[i - 1] + 21 : 12))));
  const step = Math.ceil(rows.length / Math.max(1, Math.floor((right - left) / 98)));
  return <>
    <div className="spa-bar" aria-live="polite">
      <span>{stamp(bar.t)}</span>
      {(["o", "h", "l", "c"] as const).map((key, i) =>
        <span key={key}>{["开", "高", "低", "收"][i]} <b>{bar[key].toFixed(2)}</b></span>)}
    </div>
    <svg ref={svg} tabIndex={0} role="img" aria-label={period + " 现货 K 线，左右方向键逐根查看，End 回到最新"}
      width="100%" height="276" onPointerMove={event => {
        const i = Math.floor((event.clientX - event.currentTarget.getBoundingClientRect().left - left) / dx);
        if (rows[i]) select(rows[i].t);
      }} onPointerLeave={() => select(undefined)}
      onKeyDown={event => {
        const move = { ArrowLeft: active - 1, ArrowRight: active + 1, Home: 0, End: rows.length - 1 }[event.key];
        if (move === undefined) return;
        event.preventDefault();
        select(rows[Math.min(rows.length - 1, Math.max(0, move))].t);
      }}>
      {[0, 1, 2, 3, 4].map(i => {
        const price = high - (high - low) * i / 4;
        return <g key={i}>
          <line x1={left} x2={right} y1={y(price)} y2={y(price)} stroke={paint("border")} />
          <text x={left - 6} y={y(price) + 4} textAnchor="end">{price.toFixed(2)}</text>
        </g>;
      })}
      {plan && <rect x={left} width={right - left} y={y(+plan.entry_high)}
        height={Math.max(2, y(+plan.entry_low) - y(+plan.entry_high))} fill={paint("gold-accent")} opacity=".2" />}
      {rows.map((r, i) => {
        const color = paint(r.c >= r.o ? "chart-emerald" : "chart-rose");
        return <g key={r.t}>
          {r.gap && <path d={`M${x(i) - dx / 2},6v240`} stroke={paint("ink-muted")} strokeDasharray="2 4" />}
          {index === i && <line x1={x(i)} x2={x(i)} y1={5} y2={246} stroke={paint("link")} opacity=".6" />}
          <line x1={x(i)} x2={x(i)} y1={y(r.h)} y2={y(r.l)} stroke={color} />
          <rect x={x(i) - dx * .31} width={Math.max(1, dx * .62)} y={y(Math.max(r.o, r.c))}
            height={Math.max(1, Math.abs(y(r.o) - y(r.c)))} fill={color} />
          {(rows.length - 1 - i) % step === 0 &&
            <text x={Math.min(width - 43, Math.max(left + 24, x(i)))} y={264} textAnchor="middle">
              {period.endsWith("h") ? stamp(r.t) : r.t.slice(11, 16)}
            </text>}
        </g>;
      })}
      {marks.map(({ label, price, color }, i) => <g key={label}>
        <line x1={left} x2={right} y1={y(price)} y2={y(price)} stroke={color} strokeDasharray="5 4" />
        <path d={`M${right} ${y(price)}l12 ${labels[i] - y(price)}`} stroke={color} />
        <text x={right + 16} y={labels[i] + 4} fill={color} fontWeight="600">
          {label} {price.toFixed(2)}
        </text>
      </g>)}
    </svg>
  </>;
}

export function SessionPaChart({ data }: { data: Session }) {
  const [period, setPeriod] = useState<Period>("15m");
  const [side, setSide] = useState<Plan["direction"] | "off">();
  const [all, setAll] = useState(false);
  const frame = data.frames[period];
  const plan = side === "off" ? undefined : data.plans.find(p => p.direction === side) ?? data.plans[0];
  const rows = all ? frame.candles : frame.candles.slice(-32);
  const [closed, setClosed] = useState(() => Date.now() >= Date.parse(data.market_close));
  useEffect(() => {
    if (data.historical || closed) return;
    const timer = window.setTimeout(() => setClosed(true), Date.parse(data.market_close) - Date.now());
    return () => window.clearTimeout(timer);
  }, [data.market_close, data.historical, closed]);
  const expired = data.historical || closed;
  const label = expired ? "历史复盘 · 预案已过期" : data.quiet_hours ? "静默时段 · 仅观察"
    : data.status === "paused" ? "暂停评估" : plan ? "等待条件满足 · 仅供研究" : "走势观察";
  const statusTone = expired || data.status === "paused" ? "warn" : data.quiet_hours ? "info" : plan ? "up" : "info";
  return <section className="session-pa" aria-label="现货黄金多周期图">
    <div className="spa-summary">
      <b data-status-tone={statusTone}>{label}</b>
      <span>{data.summary}</span>
    </div>
    {data.change && <div className="spa-basis">{data.change}</div>}
    <div className="spa-layout">
    <div className="spa-chart">
    <div className="spa-bar">
      <b>{data.source} · 美元/盎司</b>
      <span>北京时间</span>
    </div>
    <div className="spa-bar">
      <span>5m 图表 {stamp(data.chart_at)}</span>
      <span>15m 策略 {stamp(data.strategy_at)}</span>
      <span>整点方向 {stamp(data.direction_at)}</span>
    </div>
    <div className="spa-switch">
      <div role="group" aria-label="K 线周期">
        {periods.map(k => <button type="button" key={k} aria-pressed={period === k}
          onClick={() => setPeriod(k)}>{k.replace("h", "H")}</button>)}
      </div>
      <div role="group" aria-label="叠加策略">
        {data.plans.map(p => <button type="button" key={p.direction} aria-pressed={plan === p}
          onClick={() => setSide(p.direction)}>{p.direction === "long" ? "多头预案" : "空头预案"}</button>)}
        <button type="button" aria-pressed={!plan} onClick={() => setSide("off")}>仅 K 线</button>
      </div>
      {frame.candles.length > 32 && <button type="button" onClick={() => setAll(!all)}>{all ? "看最近 32 根" : "看全部"}</button>}
    </div>
    {rows.length ? <Candles key={period} rows={rows} period={period} plan={plan} />
      : <div>该周期缺少已收盘行情。</div>}
    <div className="spa-bar">
      {plan && <b>条件入场 {plan.entry_low}–{plan.entry_high}</b>}
      <span>{rows.length} 根已收盘 · 悬停或用 ← → 查看</span>
      {rows.some(r => r.gap) && <span>竖虚线处行情不连续</span>}
    </div>
    <div className="spa-read">{frame.judgment}。</div>
    {frame.evidence.length > 0 && <details className="spa-basis">
      <summary>查看该周期的收盘与结构依据</summary>
      {frame.evidence.map(line => <div key={line}>{line}</div>)}
      {plan && <div>{plan.target_basis}</div>}
    </details>}
    </div>
    <aside className="spa-plan" aria-label="短线预案明细">
      {plan ? <PlanDetails plan={plan} /> : <>
        <h3>四个周期的最新收盘</h3>
        {periods.map(k => <div key={k} className="spa-period">
          <b>{k.replace("h", "H")}　{stamp(data.frames[k].candles.slice(-1)[0]?.t ?? null)}</b>
          <p>{data.frames[k].judgment}</p>
        </div>)}
      </>}
    </aside>
    </div>
  </section>;
}

function PlanDetails({ plan }: { plan: Plan }) {
  return <>
    <h3>{plan.title}</h3>
    <dl className="spa-prices">
      <div data-plan-role="entry"><dt>条件入场区</dt><dd>{plan.entry_low}–{plan.entry_high}</dd></div>
      <div data-plan-role="stop"><dt>结构止损</dt><dd>{plan.stop}</dd></div>
      <div data-plan-role="tp1"><dt>TP1 · 第一目标</dt><dd>{plan.tp1} <small>{plan.rr1}R</small></dd></div>
      <div data-plan-role="tp2"><dt>TP2 · 第二目标</dt><dd>{plan.tp2} <small>{plan.rr2}R</small></dd></div>
    </dl>
    <div className="spa-risk">最不利入场风险 {plan.stop_distance_usd} 美元/盎司，未计点差和滑点。</div>
    <h4>入场条件</h4><p>{plan.condition}</p>
    <h4>分批退出</h4><p>{plan.management}</p>
    <h4>失效条件</h4><p>{plan.invalidation}</p>
  </>;
}
