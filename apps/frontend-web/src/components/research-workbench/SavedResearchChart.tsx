import { record } from '@/adapters/researchWorkbench';
import { validResearchTimestamp } from '@/adapters/researchEvidence';
import { goldSourceLabel, researchDate, researchQuality, researchTime } from '@/components/gold-workspace/goldPresentation';
import { RecordDetails, savedText, text } from './savedPresentation';

type SavedPoint = { date: string; time: number; value: number | null; source_id: string | null; source_version: string | null };
function instant(value: unknown): number | null {
  if (typeof value !== 'string') return null;
  if (researchDate(value)) return Date.parse(`${value}T00:00:00Z`);
  return validResearchTimestamp(value) ? Date.parse(value) : null;
}
function pointsOf(series: Record<string, unknown>): Array<SavedPoint | null> {
  return (Array.isArray(series.points) ? series.points : []).map(value => {
    const p = record(value), time = instant(p.date);
    if (time == null) return null;
    return { date: p.date as string, time,
      value: typeof p.value === 'number' && Number.isFinite(p.value) && (p.unit == null || p.unit === series.unit) ? p.value : null,
      source_id: text(p.source_id) ?? text(series.source_id), source_version: text(p.source_version) ?? text(series.source_version) };
  });
}
const number = (value: number) => new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6 }).format(value);
const axisNumber = (value: number) => value !== 0 && (Math.abs(value) < .0001 || Math.abs(value) >= 1e9) ? value.toExponential(2) : number(value);
// Match the oracle's three divisions (four for a flat series), retaining a
// finite normalized scale for extreme saved values.
function axis(values: number[]) {
  const lo = values.length ? Math.min(...values) : 0, hi = values.length ? Math.max(...values) : 1;
  const flat = lo === hi;
  let bottom = flat ? lo - 1 : lo, top = flat ? hi + 1 : hi;
  if (bottom === top) {
    bottom = lo > 0 ? lo / 2 : lo;
    top = lo > 0 ? lo : lo / 2;
  }
  const divisions = flat ? 4 : 3;
  return { bottom, top, ticks: Array.from({ length: divisions + 1 }, (_, i) => bottom * (1 - i / divisions) + top * (i / divisions)) };
}
const axisDate = (date: string, intraday: boolean) => intraday && date.length > 10 ? date.slice(11, 16) : date.slice(5, 10);

/** Optional saved continuity metadata is deliberately conservative: no declaration,
 * cadence/calendar or unified versioned source means points only. Never interpolate
 * a gap. `continuity: continuous` plus `interval_ms` or `expected_dates` describes
 * saved chart sampling, not financial eligibility. An explicit calendar also
 * supports uneven intraday samples without guessing their expected intervals.
 */
function Facet({ series, fallback, index, xDomain, daily }: { series: Record<string, unknown>; fallback: string; index: number; xDomain: [number, number] | null; daily: boolean }) {
  const plot = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(420);
  useEffect(() => {
    const node = plot.current;
    if (!node || typeof ResizeObserver === 'undefined') return;
    const resize = () => { if (node.clientWidth > 0) setWidth(node.clientWidth); };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const label = savedText(series.label, fallback), unit = text(series.unit), points = pointsOf(series);
  const finite = points.filter((p): p is SavedPoint & { value: number } => p != null && p.value != null && unit != null);
  const last = points[points.length - 1], values = finite.map(p => p.value);
  const { bottom, top, ticks: yTicks } = axis(values);
  const x = (t: number) => xDomain && xDomain[0] !== xDomain[1] ? 48 + (t - xDomain[0]) / (xDomain[1] - xDomain[0]) * (width - 68) : (48 + width - 20) / 2;
  const scale = Math.max(Math.abs(bottom), Math.abs(top), Number.MIN_VALUE);
  const y = (v: number) => 178 - ((v / scale - bottom / scale) / (top / scale - bottom / scale)) * 150;
  const timed = points.filter((p): p is SavedPoint => p != null);
  const ordered = timed.every((p, i) => i === 0 || p.time > timed[i - 1].time);
  const samePrecision = timed.every(p => (p.date.length === 10) === (timed[0].date.length === 10));
  const unified = !!text(series.source_id) && !!text(series.source_version) && points.every(p => !p || p.source_id === series.source_id && p.source_version === series.source_version);
  const cadence = typeof series.interval_ms === 'number' && Number.isFinite(series.interval_ms) && series.interval_ms > 0 ? series.interval_ms : null;
  const calendar = Array.isArray(series.expected_dates) ? series.expected_dates : [];
  const calendarTimes = calendar.map(instant);
  const validCalendar = calendar.length > 0 && calendarTimes.every((t, i) => t != null && (i === 0 || t > calendarTimes[i - 1]!)) && timed.every(p => calendar.includes(p.date));
  const calendarDeclared = series.expected_dates != null;
  const canConnect = series.continuity === 'continuous' && ordered && samePrecision && unified && (calendarDeclared ? validCalendar : cadence != null);
  const links = canConnect ? points.flatMap((p, i) => {
    const previous = points[i - 1];
    const adjacent = p && previous && (calendarDeclared ? calendar.indexOf(p.date) === calendar.indexOf(previous.date) + 1 : p.time - previous.time === cadence);
    return p?.value != null && previous?.value != null && adjacent ? [{ previous, p }] : [];
  }) : [];
  const intraday = !!xDomain && xDomain[1] - xDomain[0] < 86400000;
  const color = ['var(--brand-link)', 'var(--v322-chart-blue)', 'var(--v322-chart-purple)'][index % 3];
  const shown = finite.length > 0;
  const precision = typeof series.display_precision === 'number' && Number.isInteger(series.display_precision) && series.display_precision >= 0 && series.display_precision <= 6 ? series.display_precision : 6;
  const tickStep = Math.abs(yTicks[1] - yTicks[0]);
  const scalePrecision = Math.min(6, Math.max(0, -Math.floor(Math.log10(Math.max(tickStep, .000001)))));
  const tickPrecision = typeof series.display_precision === 'number' ? Math.max(precision, scalePrecision) : scalePrecision;
  const tickLabel = (value: number) => value !== 0 && (Math.abs(value) < .0001 || Math.abs(value) >= 1e9) ? axisNumber(value) : value.toFixed(tickPrecision);
  const display = (value: number) => `${series.show_sign === true && value > 0 ? '+' : ''}${new Intl.NumberFormat('zh-CN', { maximumFractionDigits: precision }).format(value)}`;
  const ticks = finite.filter((_, i) => finite.length <= 5 || [0, Math.floor((finite.length - 1) / 3), Math.floor((finite.length - 1) * 2 / 3), finite.length - 1].includes(i));
  return <section className="v322-response-facet" style={{ '--v322-series-color': color } as React.CSSProperties} aria-label={label}>
    {daily ? <h2 className="v322-facet-title">{label}</h2> : <><div className="v322-facet-label">{label}</div>
    <p className="v322-facet-value" title={last?.value != null ? `原值 ${last.value} ${unit ?? ''}` : undefined}>{unit && last?.value != null ? display(last.value) : '—'}<small>{unit ?? '单位待补'}</small></p></>}
    <div className="v322-plot-frame" ref={plot}><svg className="v322-saved-plot" viewBox={`0 0 ${width} 210`} role="img" aria-label={`${label} · ${unit ?? '单位待补'} · ${shown ? `已存观测${links.length ? '序列' : '点'}` : '观测序列暂缺'}`}>
      <title>{`${label}；各自单位，不按跨图斜率比较强弱`}</title>
      <text x="48" y="16">{unit ?? '单位待补'}</text>
      {shown ? yTicks.map((value, i) => <g key={i}><line className="v322-gridline" x1="48" x2={width - 20} y1={y(value)} y2={y(value)} /><text x="40" y={y(value) + 4} textAnchor="end">{tickLabel(value)}</text></g>) : [28, 78, 128, 178].map(y => <g key={y}><line className="v322-gridline" x1="48" x2={width - 20} y1={y} y2={y} /><text x="40" y={y + 4} textAnchor="end">—</text></g>)}
      {links.map(({ previous, p }, i) => <line key={`l${i}`} className="v322-series-line" x1={x(previous.time)} x2={x(p.time)} y1={y(previous.value!)} y2={y(p.value!)} />)}
      {finite.map((p, i) => <circle key={`p${i}`} className="v322-series-point" cx={x(p.time)} cy={y(p.value)} r="3.5" tabIndex={0} aria-label={`${p.date} · ${p.value} ${unit}`}><title>{`${p.date} · ${p.value} ${unit}`}</title></circle>)}
      {ticks.map((p, i) => <text key={`d${i}`} x={x(p.time)} y="203" textAnchor={ticks.length === 1 ? 'middle' : i === 0 ? 'start' : i === ticks.length - 1 ? 'end' : 'middle'}>{axisDate(p.date, intraday)}</text>)}
      {!shown ? <text x={(48 + width - 20) / 2} y="203" textAnchor="middle">观察日期待补</text> : null}
    </svg>{!shown ? <div className="v322-chart-gap" role="note"><strong>{unit ? '观测序列暂缺' : '单位或序列暂缺'}</strong><p>{savedText(series.missing_reason, '保留资料缺口，不补零、不生成走势。')}</p></div> : null}</div>
    <p className="v322-chart-caption">{shown ? links.length ? '已存连续区段 · 缺口断开' : '独立观测点 · 连续性待核' : '等待已存观测'} · {goldSourceLabel(text(series.source_id))} · 质量 {researchQuality(text(series.quality_status) ?? 'unknown')}</p>
  </section>;
}
export function SavedResearchChart({ value, daily = false }: { value: unknown; daily?: boolean }) {
  const raw = record(value), series = Array.isArray(raw.series) ? raw.series.map(record) : Array.isArray(value) ? value.map(record) : [];
  const dates = series.flatMap(s => pointsOf(s).flatMap(p => p ? [p.time] : []));
  const xDomain: [number, number] | null = dates.length ? [Math.min(...dates), Math.max(...dates)] : null;
  const fallback = daily ? ['黄金日频结构', '实际利率日频背景'] : ['黄金响应', '利率响应', '美元响应'];
  const facets = series.length ? [...series, ...Array.from({ length: Math.max(0, fallback.length - series.length) }, (_, i) => ({ label: fallback[series.length + i] }))] : fallback.map(label => ({ label }));
  return <>
    {!daily ? <p className="v322-chart-window">{savedText(raw.window, '比较窗口待补')} · 相同比较起点，单位各自标注；不按跨图斜率比较冲击强弱。</p> : null}
    <div className={`v322-response-grid${daily ? ' v322-daily-grid' : ''}`}>{facets.map((s, i) => <Facet key={i} series={s} fallback={fallback[i] ?? '已存序列'} index={i} xDomain={xDomain} daily={daily} />)}</div>
    <RecordDetails value={value} label="原样本口径与完整来源记录"><p>{savedText(raw.window, '比较窗口待补')} · 截止 {researchTime(raw.as_of)}。仅按已存日期定位，日频对照不拼接盘中报价。图形不证明因果或跨资产一致性；显式连续性、采样间隔或预期日期表、统一版本来源齐备时才连接相邻点。</p></RecordDetails>
  </>;
}
import { useEffect, useRef, useState } from 'react';
