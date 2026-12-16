import { lazy, Suspense, type ReactNode } from "react";
import type { MarketMonitorHistoryPoint } from "@/adapters/marketMonitor";
import { IndexedPrices, ReadingLineChart, useObservationHistory } from "./ResearchComparisonCharts";
import { ResearchTake, ResearchMetrics, type ReadingReport } from "./ResearchReadingLayout";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { goldNumber } from "./GoldEvidenceMatrix";
import { researchTime } from "./goldPresentation";

const CandleChart = lazy(() => import("@/components/charts/EChartBox").then(module => ({ default: module.EChartBox })));

const fields = [
  { key: "XAUUSD", label: "黄金现货", unit: "美元/盎司" },
  { key: "DXY", label: "美元指数", unit: "指数点" },
  { key: "REAL_10Y", label: "10Y 实际利率", unit: "%" },
] as const;

/** Columns are observation dates. A complete column says nothing about intraday synchrony. */
function DateCoverage({ rows, end, onChange }: {
  rows: MarketMonitorHistoryPoint[]; end: string; onChange: (date: string) => void;
}) {
  const chosen = rows.find(row => row.date === end);
  const visible = rows.filter(row => row.date <= end);
  const complete = visible.filter(row => fields.every(f => row[f.key] != null)).length;
  return <figure className="edition-coverage">
    <figcaption><strong>哪些观察日可以逐项对读？</strong><span>截至所选日期，三项都有原值 {complete} / {visible.length} 个观察日</span></figcaption>
    <div className="edition-coverage-body">
      <div className="edition-coverage-labels">{fields.map(f => <span key={f.key}>{f.label}</span>)}</div>
      <div className="edition-coverage-grid" role="group" aria-label="选择日频资料观察日"
        style={{ gridTemplateColumns: `repeat(${rows.length},minmax(0,1fr))` }}>
        {rows.map((row, i) => <button type="button" key={row.date} aria-pressed={row.date === end} tabIndex={row.date === end ? 0 : -1}
          aria-label={row.date + " " + (row.date > end ? "切换到此日" : fields.map(f => f.label + " " + goldNumber(row[f.key] ?? null)).join("，"))}
          title={row.date} onClick={() => onChange(row.date)} onKeyDown={event => {
            const next = event.key === "ArrowRight" ? Math.min(i + 1, rows.length - 1) : event.key === "ArrowLeft" ? Math.max(0, i - 1)
              : event.key === "Home" ? 0 : event.key === "End" ? rows.length - 1 : null;
            if (next !== null) {
              event.preventDefault(); onChange(rows[next].date);
              event.currentTarget.parentElement?.querySelectorAll("button")[next]?.focus();
            }
          }}>{fields.map(f => <span key={f.key} data-present={row.date <= end && row[f.key] != null} aria-hidden="true">{row.date <= end && row[f.key] == null ? "–" : ""}</span>)}</button>)}
      </div>
    </div>
    <div className="edition-coverage-range"><span>{rows[0].date}</span><span>实色为有记录，横线为缺值</span><span>{rows[rows.length - 1].date}</span></div>
    {chosen && <p className="edition-coverage-readout"><strong>{chosen.date}</strong>{fields.map(f =>
      <span key={f.key}>{f.label} <b>{goldNumber(chosen[f.key] ?? null)}</b>{chosen[f.key] != null ? " " + f.unit : ""}</span>)}</p>}
  </figure>;
}

function WindowReadings({ rows, intervals = false }: { rows: MarketMonitorHistoryPoint[]; intervals?: boolean }) {
  const end = rows[rows.length - 1];
  if (!end) return <p>尚无日频观测。</p>;
  const weekStart = new Date(Date.parse(end.date + "T00:00:00Z") - 7 * 86_400_000).toISOString().slice(0,10);
  const pairs: [string, MarketMonitorHistoryPoint | undefined, MarketMonitorHistoryPoint][] = intervals ?
    rows.slice(1).map((row, i) => ["相邻观察",rows[i],row]) : [
      ["相邻观察",rows[rows.length - 2],end], ["近七日内",rows.find(r => r.date >= weekStart && r.date < end.date),end],
      ["本月至今",rows.find(r => r.date.startsWith(end.date.slice(0,7)) && r.date < end.date),end],
    ];
  return <table className="analysis-table reading-window-table"><thead><tr><th>观察窗口</th>{fields.map(f => <th key={f.key}>{f.label}（{f.unit}）</th>)}</tr></thead>
    <tbody>{pairs.map(([name,a,b]) => <tr key={name + b.date}><th scope="row">{name}<small>{a?.date.slice(5) ?? "—"} → {b.date.slice(5)}</small></th>
      {fields.map(f => <td key={f.key}>{a?.[f.key] == null ? "—" : goldNumber(a[f.key]!)} → {b[f.key] == null ? "—" : goldNumber(b[f.key]!)}</td>)}
    </tr>)}</tbody></table>;
}

/** Independent observations retain their own dates and sources, including when compared with an archived report. */
export function ResearchObservationHistory({ spotOnly = false, through, onChange, report, review }: {
  spotOnly?: boolean; through: string; onChange: (date: string) => void; report?: ReadingReport; review?: ReactNode;
}) {
  const { history, rows: chronological, notice } = useObservationHistory();
  if (notice || !history) return <section className="analysis-panel">{notice}</section>;
  if (!chronological.length) return <p className="analysis-panel">当前窗口没有日频观测。</p>;
  const end = through || chronological[chronological.length - 1]!.date;
  const rows = chronological.filter(r => r.date <= end);
  const last = rows[rows.length - 1], previous = rows[rows.length - 2];
  if (last?.date !== end) return <p className="analysis-note" role="status">所选日期缺少观测。
    <button type="button" className="gold-text-button" onClick={() => onChange(chronological[chronological.length - 1]!.date)}>查看最近观测日</button></p>;
  const hasCandles = rows.some(row => row.xauusd_ohlc);
  const picker = <label className="analysis-date">{spotOnly ? "日线截止" : "诊断观察截止"} <select value={end} onChange={ev => onChange(ev.target.value)}>
    {[...chronological].reverse().map(r => <option key={r.date}>{r.date}</option>)}</select></label>;
  const val = (n: number | null | undefined) => n == null ? "—" : goldNumber(n);
  const bar = last.xauusd_ohlc, all = fields.every(f => last[f.key] != null && previous?.[f.key] != null);
  const reclaim = report?.key_levels.find(r => r.role === "reclaim" && typeof r.price === "number");
  return <div className="analysis-view">
    {spotOnly ? <>
      <ResearchMetrics label="现货观察与报告价位" items={[
        {label:"独立现货日收",value:val(last.XAUUSD),note:end + " · USD/oz"}, {label:"当日已观察低点",value:val(bar?.low),note:end + " · 日线低点"},
        {label:"本版待收复位",value:val(reclaim?.price as number | undefined),note:report?.trade_date || "报告未提供"}, {label:"当日已观察高点",value:val(bar?.high),note:end + " · 日线高点"},
      ]}/>
      <div className="analysis-grid"><article className="analysis-panel"><header><h3>现货日线与独立报价</h3>{picker}</header>
      {hasCandles ? <div role="group" aria-label="XAUUSD 独立日线蜡烛图，美元每盎司">
      <Suspense fallback={<p role="status">正在载入日线图…</p>}><CandleChart height={238} option={palette => ({
        animation: false,
        grid: { left: 65, right: 20, top: 26, bottom: 28 },
        tooltip: { trigger: "axis", renderMode: "richText", axisPointer: { type: "cross" } },
        xAxis: { type: "category", data: rows.map(row => row.date), axisLabel: { color: palette.inkMuted } },
        yAxis: { type: "value", scale: true, name: "美元/盎司", axisLabel: { color: palette.inkMuted }, splitLine: { lineStyle: { color: palette.grid } } },
        series: [{ type: "candlestick", name: "XAUUSD", data: rows.map(row => {
          const bar = row.xauusd_ohlc;
          return bar ? [bar.open, bar.close, bar.low, bar.high] : ["-", "-", "-", "-"];
        }), itemStyle: { color: palette.emerald, color0: palette.rose, borderColor: palette.emerald, borderColor0: palette.rose } }],
      })} /></Suspense>
      <ResearchDetails label="日线开高低收原值"><table className="analysis-table"><thead><tr>{["观察日", "开盘", "最高", "最低", "收盘"].map(col => <th key={col}>{col}</th>)}</tr></thead>
        <tbody>{[...rows].reverse().map(row => <tr key={row.date}><th scope="row">{row.date}</th>{(["open", "high", "low", "close"] as const).map(field =>
          <td key={field}>{goldNumber(row.xauusd_ohlc?.[field] ?? null)}</td>)}</tr>)}</tbody></table></ResearchDetails>
    </div> : <p>窗口内没有可核验的现货日线。</p>}
      <small>独立现货日线 · 读取于 {researchTime(history.generated_at)}</small></article>{review}</div>
    </> : <>
      <div className="analysis-toolbar reading-diagnostic-control">{picker}<small>仅查看所选日期及以前的日频观测 · 事后回看</small></div>
      <ResearchTake title="黄金与宏观背离" text={end + " 的独立日线记录中，黄金收盘 " + val(last.XAUUSD) + " 美元/盎司，美元指数 " + val(last.DXY) +
        "。"+ (all ? "两个端点均有黄金、美元与实际利率原值，可逐项对读。" : "部分指标缺少同窗端点，价格传导仍待验证。")}
        next="核对两端的金价、美元和实际利率，并用对应时点的资金证据检查竞争解释。" />
      <ResearchMetrics label="诊断日的原始观察" items={[
        ...fields.map(f => ({label:f.label,value:val(last[f.key]),note:f.unit + " · " + end})),
        {label:"同窗核验",value:all ? "两端可读" : "端点不足",note:previous ? previous.date + " → " + end : "尚无前一观察日"},
      ]}/>
      <div className="analysis-grid"><article className="analysis-panel"><h3>黄金与美元 · 基期 100</h3><IndexedPrices rows={rows} history={history} /></article>
        <article className="analysis-panel"><h3>实际收益率 · 同日期</h3><ReadingLineChart dates={rows.map(r => r.date)} label="10 年期实际收益率" unit="%" daily
          lines={[{name:"10Y 实际收益率",color:"purple",pointsOnly:history.series_metadata?.REAL_10Y?.line_eligible === false,values:rows.map(r => r.REAL_10Y ?? null)}]} />
          <small>{history.series_sources?.REAL_10Y?.source ?? "来源未提供"} · 日频原值</small></article></div>
      <div className="analysis-grid"><article className="analysis-panel"><h3>多期限传导对照</h3><WindowReadings rows={rows} /></article>
        <article className="analysis-panel"><h3>逐观察间隔诊断</h3><div className="reading-intervals"><WindowReadings rows={rows} intervals /></div></article></div>
      <article className="analysis-panel"><DateCoverage rows={chronological} end={end} onChange={onChange} />
        <small>独立日频资料 · 读取于 {researchTime(history.generated_at)}。同一日的报价与官方利率可能来自不同时区。</small></article>
    </>}
    {history.degraded && <p className="analysis-note">{history.coverage_note || history.message || "部分序列缺失"}</p>}
  </div>;
}
