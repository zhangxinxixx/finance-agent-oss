import { useCallback, useId, useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";
import { pairedFiniteSegments, scaleLinear } from "@/components/charts/AnalysisChart";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { FATabBar } from "@/components/shared/FATabBar";
import type { GateFootprint, GateFlowPoint, GateFlowSnapshot, useGateFlow } from "@/hooks/useGateFlow";
import { GateFlowMatrix } from "./GateFlowMatrix";
import "./GateFlowDesk.css";

const spans = [{ value: "24", label: "24 小时" }, { value: "12", label: "12 小时" }, { value: "6", label: "6 小时" }];
const lines = { mark_price: "标记价", cvd: "累计差 CVD", open_interest: "总持仓" };
type Line = keyof typeof lines;
const bjt = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const stamp = (time: number) => bjt.format(time * 1000);
const qty = (n: number | null, signed = false) => n == null ? "—" : n.toLocaleString("zh-CN", {
  maximumFractionDigits: 4, signDisplay: signed ? "exceptZero" : "auto",
});
const short = (n: number | null) => n == null ? "—" : n.toLocaleString("zh-CN", { notation: "compact", maximumFractionDigits: 2 });

function Totals({ data }: { data: GateFlowSnapshot }) {
  const last = data.points[data.points.length - 1];
  const t = data.totals;
  return <dl className="gate-flow-totals" aria-label="24 小时全窗口汇总">
    <div><dt>标记价 · USDT</dt><dd>{qty(last.mark_price)}</dd><dd>24h 变化 {qty(t.price_change, true)}</dd></div>
    <div><dt>大户多仓增减 · 张</dt><dd>{qty(t.top_long_change, true)}</dd><dd>期末 {qty(last.top_long)}</dd></div>
    <div><dt>大户空仓增减 · 张</dt><dd>{qty(t.top_short_change, true)}</dd><dd>期末 {qty(last.top_short)}</dd></div>
    <div><dt>总持仓增减 · 张</dt><dd>{qty(t.oi_change, true)}</dd><dd>期末 {qty(last.open_interest)}</dd></div>
    <div><dt>24h 主动净差 · 张</dt><dd>{qty(t.delta, true)}</dd>
      <dd title={`主动买入 ${qty(t.buy)} 张，主动卖出 ${qty(t.sell)} 张`}>买 / 卖 {short(t.buy)} / {short(t.sell)}</dd></div>
  </dl>;
}

interface Cursor {
  points: GateFlowPoint[];
  activeIndex: number;
  onPreview: (index: number | null) => void;
  onPin: (index: number) => void;
}

function Trend({ points, activeIndex, onPreview, onPin, line }: Cursor & { line: Line }) {
  const fillId = useId();
  const { paths, min, max, size } = useMemo(() => {
    const paths = pairedFiniteSegments(points.map(p => p.time), points.map(p => p[line]));
    const values = paths.flat().map(p => p.y);
    const size = Math.max(...points.map(p => p.delta == null ? 0 : Math.abs(p.delta)));
    return { paths, min: Math.min(...values), max: Math.max(...values), size };
  }, [points, line]);
  const width = 960 / points.length;
  const x = (i: number) => (i + .5) * width;
  const y = (v: number) => scaleLinear(v, [min, max], [83, 8]);
  const active = points[activeIndex];
  const value = active[line];
  const locate = (e: PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    return Math.max(0, Math.min(points.length - 1, Math.floor((e.clientX - rect.left) / rect.width * points.length)));
  };
  return <div className="gate-trend">
    <div className="gate-axis"><span>{paths.length ? (line === "mark_price" ? qty(max) : short(max)) : "—"}</span>
      <span>{paths.length ? (line === "mark_price" ? qty(min) : short(min)) : "—"}</span><span>成交净差 Δ</span></div>
    <svg viewBox="0 0 960 150" preserveAspectRatio="none" role="img" aria-label={lines[line] + "与每 15 分钟成交净差"}
      onPointerMove={e => onPreview(locate(e))} onPointerLeave={() => onPreview(null)}
      onPointerDown={e => onPin(locate(e))}>
      <defs><linearGradient id={fillId} x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stopColor="var(--chart-gold)" stopOpacity=".22" />
        <stop offset="1" stopColor="var(--chart-gold)" stopOpacity="0" />
      </linearGradient></defs>
      {[8, 45, 83, 121].map(h => <line key={h} x1={0} y1={h} x2={960} y2={h} stroke={h === 121 ? "var(--border)" : "var(--chart-grid)"} />)}
      {points.map((point, i) => {
        const bar = point.delta && size ? point.delta / size * 26 : 0;
        return <g key={point.time}>
          {point.time % 3600 === 0 && <line x1={i * width} x2={i * width} y1="1" y2="150" stroke="var(--chart-grid)" />}
          {point.delta == null ? <rect x={i * width + 1} width={width - 2} y="96" height="51" fill="var(--bg-hover)" /> :
            <rect x={i * width + 1} width={width - 2} y={121 - Math.max(bar, 0)}
              height={bar === 0 ? 1 : Math.max(Math.abs(bar), 1)} fill={bar === 0 ? "var(--fg-4)" : bar > 0 ? "var(--up)" : "var(--down)"} />}
        </g>;
      })}
      {paths.map(path => {
        const first = path[0], last = path[path.length - 1];
        const coords = path.map(p => x(p.index) + "," + y(p.y)).join(" ");
        return path.length === 1
          ? <circle key={first.index} cx={x(first.index)} cy={y(first.y)} r="2" fill="var(--chart-gold)" />
          : <g key={first.index}>
            <polygon points={x(first.index) + ",91 " + coords + " " + x(last.index) + ",91"} fill={"url(#" + fillId + ")"} />
            <polyline points={coords} fill="none" stroke="var(--chart-gold)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
          </g>;
      })}
      <line x1={x(activeIndex)} x2={x(activeIndex)} y1="0" y2="150" stroke="var(--ink-2)" strokeDasharray="3 3" />
      {value != null && <circle cx={x(activeIndex)} cy={y(value)} r="3.5" fill="var(--chart-gold)" stroke="var(--bg-surface)" />}
    </svg>
    <div className="gate-trend-current">
      <span>{stamp(active.time).slice(-5)}</span>
      <strong>{qty(value, line === "cvd")}</strong>
      <span>{line === "mark_price" ? "USDT" : "张"}</span>
      <strong>{qty(active.delta, true)}</strong>
    </div>
  </div>;
}

function Heatmap({ data }: { data: GateFlowSnapshot }) {
  const [span, setSpan] = useState("24");
  const [line, setLine] = useState<Line>("mark_price");
  const [pin, setPin] = useState<number | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const points = useMemo(() => data.points.slice(-Number(span) * 4), [data.points, span]);
  const activeIndex = hover ?? pin ?? points.length - 1;
  const active = points[activeIndex];
  const onPin = useCallback((index: number) => { setPin(index); setHover(null); }, []);
  const cursor = { points, activeIndex, onPreview: setHover, onPin };
  return <>
    <div className="gate-chart-tools">
      <div role="group" aria-label="走势指标" className="gate-lines">
        {(Object.keys(lines) as Line[]).map(key => <button key={key} type="button" aria-pressed={line === key}
          onClick={() => setLine(key)}>{lines[key]}</button>)}
      </div>
      <div className="gate-current-clock">{stamp(active.time)} – {stamp(active.time + 900).slice(-5)}
        {pin != null && <button type="button" className="v338-text-link" onClick={() => setPin(null)}>回到末格</button>}
      </div>
      <FATabBar ariaLabel="显示范围" tabs={spans} value={span} onChange={s => { setSpan(s); setPin(null); setHover(null); }} />
    </div>
    <Trend {...cursor} line={line} />
    <GateFlowMatrix {...cursor} />
    <div className="gate-legend">
      <span className="gate-legend-label">每格 15 分钟</span>
      <span><i className="gate-pos" />增加 / 买入</span><span><i className="gate-neg" />减少 / 卖出</span>
      <span><i className="gate-liq" />强平</span><span>· 零值　▧ 缺测</span>
      <span>颜色深浅按行比较。悬停查看，点击固定。</span>
    </div>
    <div className="gate-time-slice" aria-label="所选 15 分钟明细">
      <strong>{stamp(active.time)} 起</strong>
      {!active.observed ? <span>此时段没有观测</span> : <>
        <span>大户多仓 <b>{qty(active.top_long)}</b> 张</span>
        <span>大户空仓 <b>{qty(active.top_short)}</b> 张</span>
        <span>主动买 / 卖 <b>{qty(active.buy)} / {qty(active.sell)}</b> 张</span>
        <span>持多 / 持空 <b>{qty(active.long_users)} / {qty(active.short_users)}</b> 人</span>
      </>}
    </div>

  </>;
}

const prints = new Intl.NumberFormat("zh-CN", { notation: "compact", maximumSignificantDigits: 3, useGrouping: false });
const minute = (time: number) => stamp(time).slice(-5);

function Footprint({ tape }: { tape: GateFootprint }) {
  const [selected, setSelected] = useState(() => {
    for (let col = tape.columns.length - 1; col >= 0; col--) {
      const row = tape.rows.findIndex(band => band.cells[col] != null);
      if (row >= 0) return [row, col];
    }
    return [0, 0];
  });
  const [preview, setPreview] = useState<number[] | null>(null);
  if (!tape.rows.length) return <p>该小时未收到逐笔成交，无法展示价位分布。</p>;
  const [r, c] = preview ?? selected;
  const band = tape.rows[r];
  const cell = band.cells[c];
  const limit = tape.status === "limited";
  const maxSize = Math.max(...tape.rows.flatMap(row => row.cells.flatMap(v => v ? [v.buy, v.sell] : [])));
  const maxBand = Math.max(...tape.rows.map(row => row.total));
  const missing = limit ? "样本未覆盖" : "未见成交";
  function move(e: KeyboardEvent<HTMLButtonElement>, row: number, col: number) {
    switch (e.key) {
      case "ArrowRight": col++; break;
      case "ArrowLeft": col--; break;
      case "ArrowDown": row++; break;
      case "ArrowUp": row--; break;
      case "Home": col = 0; break;
      case "End": col = tape.columns.length - 1; break;
      default: return;
    }
    e.preventDefault();
    const target = e.currentTarget.closest("table")?.querySelector<HTMLButtonElement>(`[data-print="${row}-${col}"]`);
    target?.focus();
  }
  const shade = (value: number, side: "up" | "down") => value > 0
    ? `color-mix(in srgb, var(--${side}) ${12 + 41 * Math.sqrt(value / maxSize)}%, var(--bg-surface))`
    : undefined;
  return <div className="gate-print">
    <div className="gate-legend">
      <strong>{stamp(tape.start)} – {minute(tape.end)} · {qty(tape.trade_count)} 笔</strong>
      <span><i className="gate-neg" />左侧主动卖</span><span><i className="gate-pos" />右侧主动买</span>
      <span>每列 5 分钟 · 价带宽 {qty(tape.step)} USDT · 数量为张</span>
    </div>
    {limit && <p role="status">已达单页 1,000 笔上限，仅统计返回的样本。空白不代表没有成交。</p>}
    <div className="gate-time-slice" aria-live="polite">
      <strong>{minute(tape.columns[c].time)} – {minute(tape.columns[c].time + 300)}</strong>
      <span>价格 {qty(band.low)} 至 {qty(band.high)} USDT（不含上界）</span>
      {cell ? <><span>主动卖 <b>{qty(cell.sell)}</b> 张</span><span>主动买 <b>{qty(cell.buy)}</b> 张</span>
        <span>净差 <b>{qty(cell.delta, true)}</b> 张</span><span>{cell.trades} 笔</span></> : <span>{missing}</span>}
    </div>
    <div className="market-table-scroll">
      <table aria-label="Gate 逐价成交足迹" onPointerLeave={() => setPreview(null)}>
        <thead><tr><th scope="col">价格下界</th>{tape.columns.map(col =>
          <th key={col.time} scope="col">{minute(col.time)}</th>)}<th scope="col">价带成交</th></tr></thead>
        <tbody>{tape.rows.map((row, i) => <tr key={row.low}>
          <th scope="row">{qty(row.low)}</th>
          {row.cells.map((v, j) => <td key={j}>
            <button type="button" data-print={i + "-" + j} data-current={i === r && j === c}
              tabIndex={selected[0] === i && selected[1] === j ? 0 : -1}
              aria-label={`${minute(tape.columns[j].time)}，${row.low} 到 ${row.high}，` +
                (v ? `主动卖 ${v.sell} 张，主动买 ${v.buy} 张，净差 ${v.delta} 张` : missing)}
              onPointerEnter={() => setPreview([i, j])} onFocus={() => { setSelected([i, j]); setPreview(null); }}
              onClick={() => setSelected([i, j])} onKeyDown={e => move(e, i, j)}>
              {v && <><span style={{ backgroundColor: shade(v.sell, "down") }}>{prints.format(v.sell)}</span>
                <span style={{ backgroundColor: shade(v.buy, "up") }}>{prints.format(v.buy)}</span></>}
            </button>
          </td>)}
          <td className="gate-band-total"><i style={{ width: maxBand ? row.total / maxBand * 100 + "%" : "0" }} />
            <span>{limit && !row.total ? "—" : prints.format(row.total)}</span></td>
        </tr>)}</tbody>
        <tfoot><tr><th scope="row">净差 Δ</th>{tape.columns.map(col =>
          <td key={col.time}>{col.delta == null ? "—" : prints.format(col.delta)}</td>)}<td>张</td></tr></tfoot>
      </table>
    </div>
    <p className="gold-orderflow-note">按 Gate 公开逐笔成交的实际时间与价格分组。颜色越深表示该侧成交量越大，悬停或用方向键查看精确张数。逐笔与上方 15 分钟合约统计分别计量。</p>
  </div>;
}

function WindowView({ data }: { data: GateFlowSnapshot }) {
  const [view, setView] = useState("heat");
  const tape = data.footprint;
  return <>
    <Totals data={data} />
    <div className="gate-view" data-view={view}>
      <div className="gate-view-switch" role="group" aria-label="订单流图表">
        <button type="button" aria-pressed={view === "heat"} onClick={() => setView("heat")}>分时热图 · 24h</button>
        <button type="button" aria-pressed={view === "prints"} onClick={() => setView("prints")}>逐价成交足迹 · 1h</button>
        {tape.status === "unavailable" && <span>足迹数据未取得</span>}
        {tape.status === "limited" && <span>足迹仅覆盖部分成交</span>}
      </div>
      {view === "heat" ? <Heatmap data={data} /> : tape.status === "unavailable"
        ? <p role="status">该窗口的逐笔采集失败，分时热图仍可查看。</p> : <Footprint tape={tape} />}
    </div>
    <details className="orderflow-disclosure">
      <summary>统计口径与来源</summary>
      <p>Gate XAU_USDT 永续，数量按交易所原始张数。大户多仓、空仓分别取平台统计的持仓量，以相邻两个时点之差表示增减，无法追踪同一批账户的开平仓。</p>
      <p>成交净差 Δ 为主动买入减主动卖出。CVD 从 {stamp(data.start)} 起累计，缩短显示范围不重置，成交缺测后停止累加。顶部汇总始终按 24 小时窗口统计。</p>
      <p>每次仅取一页 15 分钟统计及窗口末小时的一页成交，逐笔上限 1,000 笔，不翻页。两项数据均来自 Gate，独立于 CoinGlass。</p>
      <p>采集于 {stamp(Date.parse(data.retrieved_at) / 1000)} · 快照 {data.snapshot_id}</p>
      <a className="gold-orderflow-reference" href="https://www.gate.com/docs/developers/apiv4/en/futures/" target="_blank" rel="noreferrer">Gate 合约统计接口 ↗</a>
    </details>
  </>;
}

export function GateFlowDesk({ saved, capture }: ReturnType<typeof useGateFlow>) {
  const data = saved.data?.snapshot;
  const failed = saved.data?.last_attempt?.status === "failed";
  return <section className="gate-desk" aria-labelledby="gate-heading">
    <div className="gate-desk-header">
      <h2 id="gate-heading">24 小时订单流</h2><strong>Gate · XAU_USDT 永续</strong>
      {data && <>
        <span>快照 {stamp(data.start)} 至 {stamp(data.end)}</span>
        <FAStatusPill tone={data.status === "partial" ? "warn" : "neutral"} dot={false}>
          {data.observed}/96 时段{data.status === "partial" && " · 部分可用"}
        </FAStatusPill>
      </>}
      <button type="button" className="v338-btn v338-btn-sm" disabled={saved.isFetching || capture.isPending}
        onClick={() => capture.mutate()}>{capture.isPending ? "正在采集…" : "采集 Gate 24h"}</button>
    </div>
    {saved.isPending && <p role="status">正在读取本地 24 小时窗口…</p>}
    {saved.isError && <p role="alert">Gate 窗口读取失败。{data && "下方保留上次读数。"}</p>}
    {(failed || capture.isError) && <p role="alert">{failed ? "Gate 最近一次采集失败。" : "本次采集结果未确认，请先重新读取。"}{data && "下方为已保存的历史窗口。"}</p>}
    {capture.isSuccess && !saved.isError && <p role="status">{capture.data.snapshot_id !== data?.snapshot_id
      ? "本次快照与当前显示的版次不同，请核对时间。" : capture.data.inserted ? "已保存 Gate 24 小时窗口。" : "本期已保存，未重复写入。"}</p>}
    {data ? <WindowView key={data.snapshot_id} data={data} /> : saved.isSuccess &&
      <p>点击「采集 Gate 24h」获取 96 个已结束的 15 分钟时段，查看大户多空持仓、主动成交和 CVD。另取末小时成交足迹，最多 1,000 笔，不自动采集。</p>}
  </section>;
}
