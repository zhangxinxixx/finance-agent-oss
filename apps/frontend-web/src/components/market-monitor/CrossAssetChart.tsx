import { useRef, useState } from "react";
import type { CrossAssetCalendar } from "@/types/market-monitor";
import { ChartReadingGuide } from "@/components/shared/ChartReadingGuide";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { CROSS_ASSETS, crossAssetDay, locateCrossAssetEvents, type CrossAssetPoint, type CrossAssetSeries } from "./crossAssetModel";

const number = (value: number) => value.toLocaleString("zh-CN", { maximumFractionDigits: 4 });
const pointLabel = (series: CrossAssetSeries, point: CrossAssetPoint) => `${series.label} · ${point.date} · 原值 ${number(point.raw)} ${series.unit} · 坐标指数 ${number(point.index)} · 来源 ${point.source}`;
function sourceRefLine(ref: unknown): string {
  if (!ref || typeof ref !== "object") return "来源未提供名称";
  const row = ref as Record<string, unknown>;
  const name = ["name", "source_name", "title", "source"].map((key) => row[key]).find((value) => typeof value === "string" && value.trim()) as string | undefined;
  const url = typeof row.source_url === "string" ? row.source_url : typeof row.url === "string" ? row.url : "";
  return [name, url].filter(Boolean).join(" · ") || "来源未提供名称";
}
const SCENARIOS = {
  all: { label: "全部资产", note: "关注三资产各自路径；当前没有同步传导或相关系数结论。" },
  dollar: { label: "美元与利率", note: "关注美元路径；利率与黄金的传导仍须对应窗口的实际利率证据核验，图形相似不能确认。" },
  energy: { label: "能源与风险", note: "关注 Brent 与有来源事件；能源冲击是否持续、是否传导至通胀与政策仍待验证，不能直接判定黄金方向。" },
};

const displayDay = (day: number) => new Date(day * 86_400_000).toISOString().slice(0, 10);

function ObservationComparison({ series, days, activeDay, selectDay, startDate, endDate }: {
  series: CrossAssetSeries[]; days: number[]; activeDay: number | null; selectDay: (day: number) => void;
  startDate: string; endDate: string;
}) {
  const common = days.filter(day => series.every(item => item.points.some(point => point.day === day)));
  const latestCommon = common[common.length - 1];
  const selected = activeDay ?? latestCommon ?? days[days.length - 1];
  const options = days.includes(selected) || selected == null ? days : [...days, selected].sort((a, b) => a - b);
  const unit = { XAUUSD: "美元/盎司", DXY: "点", BRENT: "美元/桶" };
  return <section className="market-periods" aria-label="跨资产同日比较">
    <div className="market-periods-head">
      <div><h3>{latestCommon == null ? "暂无三项齐全的观测日" : "最近共同观测日 " + displayDay(latestCommon)}</h3>
        <p>{startDate} 至 {endDate}，三项均有数据的日期共 {common.length} 天。</p>
      </div>
      {selected != null && <label>对照日
        <select aria-label="选择对照日" value={selected} onChange={event => selectDay(Number(event.target.value))}
          onKeyDown={event => {
            const index = options.indexOf(selected);
            if (event.key === "ArrowLeft") selectDay(options[Math.max(0, index - 1)]);
            else if (event.key === "ArrowRight") selectDay(options[Math.min(options.length - 1, index + 1)]);
            else return;
            event.preventDefault();
          }}>
          {options.map(day => <option key={day} value={day}>{displayDay(day)}{common.includes(day) ? " · 齐全" : ""}</option>)}
        </select>
      </label>}
    </div>
    <table><thead><tr><th>资产</th><th>首个观测值</th><th>对照日读数</th><th>最后观测值</th><th>有效天数</th></tr></thead>
      <tbody>{series.map(item => {
        const last = item.points[item.points.length - 1];
        const point = item.points.find(row => row.day === selected);
        const cell = (sample?: CrossAssetPoint | null) => <td title={sample?.source}>
          {sample ? <>{sample.raw.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: item.key === "DXY" ? 3 : 2 })}
            <small>{sample.date}</small></> : "—"}
        </td>;
        return <tr key={item.key}>
          <th scope="row">{item.label}<small>{unit[item.key]}</small></th>
          {last ? <>{cell(item.baseline)}{cell(point)}{cell(last)}<td>{item.points.length} 天</td></>
            : <td colSpan={4} className="market-series-issue">{item.reason}</td>}
        </tr>;
      })}</tbody>
    </table>
    <p>报价和历史记录分别更新。对照日按同一日期取值，横线表示该日缺少记录。</p>
  </section>;
}

/** Presentation only: per-asset first qualified value is mapped to 100. */
export function CrossAssetChart({ series, calendar, startDate, endDate, timing }: {
  series: CrossAssetSeries[];
  calendar: CrossAssetCalendar | null;
  startDate: string;
  endDate: string;
  timing?: string;
}) {
  const [scenario, setScenario] = useState<keyof typeof SCENARIOS>("all");
  const [activeDay, setActiveDay] = useState<number | null>(null);
  const [activeEvent, setActiveEvent] = useState<number | null>(null);
  const markerRefs = useRef<Array<SVGGElement | null>>([]);
  const { markers, excluded } = locateCrossAssetEvents(calendar, startDate, endDate);
  const allPoints = series.flatMap(item => item.points);
  const days = [...new Set(allPoints.map(point => point.day))].sort((a, b) => a - b);
  const canDraw = series.every(item => item.lineEligible && item.segments.some(segment => segment.length > 1));
  const min = Math.min(100, ...allPoints.map(point => point.index));
  const max = Math.max(100, ...allPoints.map(point => point.index));
  const pad = Math.max((max - min) * 0.12, 1);
  const low = min - pad;
  const high = max + pad;
  const start = crossAssetDay(startDate)!;
  const end = crossAssetDay(endDate)!;
  const x = (day: number) => 78 + (day - start) / (end - start || 1) * 872;
  const y = (index: number) => 42 + (high - index) / (high - low) * 230;
  const tickSize = Math.max(1, 10 ** Math.floor(Math.log10(high - low)));
  const tickStep = (high - low) / tickSize > 6 ? tickSize * 2 : tickSize / 2;
  const firstTick = Math.ceil(low / tickStep) * tickStep;
  const ticks = Array.from({ length: Math.floor((high - firstTick) / tickStep) + 1 }, (_, i) => firstTick + i * tickStep);
  const selectedEventDay = activeEvent === null ? null : markers[activeEvent]?.day;
  const eventDays = new Set<number>();
  return <div className="cross-asset-chart">
    {!canDraw ? <ObservationComparison series={series} days={days} activeDay={activeDay}
      selectDay={day => { setActiveDay(day); setActiveEvent(null); }} startDate={startDate} endDate={endDate} /> : <>
    <div className="cross-asset-chart-key">
      <div className="cross-asset-legend" aria-label="跨资产图例与独立基准">{series.map(item => {
        const last = item.points[item.points.length - 1];
        return <span key={item.key} data-mark={item.lineEligible ? "line" : "point"} style={{ color: item.color }}>
          {item.label} {item.baseline && last
            ? <b>{item.baseline.date.slice(5)} 基准 {number(item.baseline.raw)} · 截至 {last.date.slice(5)}</b>
            : <b className="market-series-issue">{item.reason}</b>}
        </span>;
      })}</div>
    </div>
    <figure aria-label="黄金、美元、Brent 跨资产起点指数主图">
      <figcaption className="fa-label">{startDate} 至 {endDate} · 各自基准 = 100 · 按各自观测日绘制</figcaption>
      <div className="cross-asset-plot-scroll">
        <svg viewBox="0 0 1000 330" className="cross-asset-plot" role="group" aria-label="跨资产坐标指数，左右键切换观测日"
          tabIndex={days.length ? 0 : undefined}
          onFocus={() => setActiveDay(day => day ?? days[days.length - 1])}
          onKeyDown={event => {
            const index = activeDay == null ? days.length - 1 : days.indexOf(activeDay);
            if (event.key === "ArrowLeft") setActiveDay(days[Math.max(0, index - 1)]);
            else if (event.key === "ArrowRight") setActiveDay(days[Math.min(days.length - 1, index + 1)]);
            else if (event.key === "Home") setActiveDay(days[0]);
            else if (event.key === "End") setActiveDay(days[days.length - 1]);
            else return;
            event.preventDefault();
          }}>
          {ticks.map((value, index) => <g key={index}>
            <line
              x1="78"
              x2="950"
              y1={y(value)}
              y2={y(value)}
              stroke={value === 100 ? "var(--border-strong)" : "var(--border)"}
              strokeWidth={value === 100 ? 1.25 : 1}
              strokeDasharray={value === 100 ? "5 3" : "2 5"}
            />
            <text x="8" y={y(value) + 4} fill="var(--ink-muted)">{number(value)}</text>
          </g>)}
          {[start, start + Math.floor((end - start) / 2), end].map((day, index) => <text key={day} x={x(day)} y="310" textAnchor={index === 0 ? "start" : index === 2 ? "end" : "middle"} fill="var(--ink-muted)">{new Date(day * 86_400_000).toISOString().slice(0, 10)}</text>)}
          {markers.map((marker, index) => {
            // Events on the same date share one axis marker; each remains selectable below.
            const firstOnDate = !eventDays.has(marker.day);
            eventDays.add(marker.day);
            return <g key={`${marker.event.id}-${index}`} ref={node => { markerRefs.current[index] = node; }} className={activeEvent === index ? "cross-asset-event-active" : "cross-asset-event"}>
              <title>{`${marker.event.title} · ${marker.date} · ${marker.timeLabel}`}</title>
              {(marker.day === selectedEventDay ? activeEvent === index : firstOnDate) && <>
                <line x1={x(marker.day)} x2={x(marker.day)} y1="27" y2="278" stroke="currentColor" strokeDasharray="3 6" />
                <text x={x(marker.day)} y="20" textAnchor="middle" fill="currentColor">{marker.date.slice(5)} 事件</text>
              </>}
            </g>;
          })}
          {activeDay !== null && <line x1={x(activeDay)} x2={x(activeDay)} y1="25" y2="278" stroke="var(--ink-muted)" strokeDasharray="4 4" />}
          {series.map(item => <g key={item.key} aria-label={`${item.label}：${item.reason}`}>
            {item.lineEligible ? item.segments.filter(segment => segment.length > 1).map((segment, index) => <polyline key={index} points={segment.map(point => `${x(point.day)},${y(point.index)}`).join(" ")} fill="none" stroke={item.color} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />) : null}
            {item.points.map(point => <circle key={point.date} cx={x(point.day)} cy={y(point.index)} r={activeDay === point.day ? 6 : 4.3} fill={item.color} stroke="var(--bg-surface)" strokeWidth="1.4"
              aria-label={pointLabel(item, point)} onMouseEnter={() => setActiveDay(point.day)} onClick={() => setActiveDay(point.day)}>
              <title>{pointLabel(item, point)}</title>
            </circle>)}
          </g>)}
          {!allPoints.length ? <text x="500" y="160" textAnchor="middle" fill="var(--ink-muted)">窗口内没有可绘制的合格观测。缺数不补零。</text> : null}
        </svg>
      </div>
      <output className="cross-asset-point-detail" aria-label="同日原值" aria-live="polite">
        {activeDay === null ? "悬停或用左右键核对同日原值，缺失项显示 —。" : <>
          <strong>{new Date(activeDay * 86_400_000).toISOString().slice(0, 10)}</strong>
          {series.map(item => {
            const point = item.points.find(row => row.day === activeDay);
            return <span key={item.key} title={point?.source}>{item.label} <b>{point ? number(point.raw) + " " + item.unit : item.baseline ? "—" : "未绘制"}</b></span>;
          })}
        </>}
      </output>
    </figure></>}
    <div className="cross-asset-disclosure-bar">
    <details className="cross-asset-events"><summary>同窗事件（{markers.length}）</summary>
      <p className="fa-muted-text">仅展示日历返回且落在本窗内的有来源事件；不代表完整历史事件库。事件并列不构成唯一因果证据。{excluded ? ` ${excluded} 条因日期、精度或来源未核验而未定位。` : ""}</p>
      {markers.length ? <div className="cross-asset-event-strip">{markers.map((marker, index) => <button type="button" key={`${marker.event.id}-${index}`} title={marker.timeLabel} aria-label={`${marker.event.title} · ${marker.date} · ${marker.timeLabel}`} aria-pressed={activeEvent === index} onClick={() => { setActiveEvent(index); setActiveDay(marker.day); markerRefs.current[index]?.scrollIntoView({ block: "nearest", inline: "center" }); }}>{index + 1}. {marker.event.title} · {marker.date}</button>)}</div> : null}
      <ResearchDetails label="查看同窗事件时刻、来源与影响说明">
      {markers.length ? <ol>{markers.map((marker, index) => <li key={`${marker.event.id}-${index}`}>
        <button type="button" aria-pressed={activeEvent === index} onClick={() => { setActiveEvent(index); setActiveDay(marker.day); markerRefs.current[index]?.scrollIntoView({ block: "nearest", inline: "center" }); }}>{index + 1}. {marker.event.title} · {marker.date}</button>
        <p>{marker.timeLabel} · 精度 {marker.event.time_precision === "day" ? "日期" : marker.event.time_precision === "datetime" ? "日期时间" : marker.event.time_precision === "minute" ? "分钟" : marker.event.time_precision === "second" ? "秒" : "未核验"} · 源事件日 {marker.event.event_date ?? marker.event.start_date ?? "未提供"} · {marker.event.release_state === "released" ? "已公布" : marker.event.release_state === "upcoming" ? "待公布" : "结果待核验"}</p>
        <p>{marker.event.impact_summary ?? "来源未提供条件性影响说明。"} 事件并列不构成唯一因果证据。</p>
        <details><summary>查看事件来源</summary><ul>{marker.event.source_refs.map((ref, i) => <li key={i}>{sourceRefLine(ref)}</li>)}</ul></details>
      </li>)}</ol> : <p role="status" className="fa-muted-text">当前返回未提供可定位的同窗有来源事件；不表示窗口内没有事件。</p>}
      </ResearchDetails>
    </details>
    {canDraw && <details className="cross-asset-reading"><summary>切换研究场景</summary>
    <div className="cross-asset-controls" role="group" aria-label="跨资产关注场景">
      {Object.entries(SCENARIOS).map(([key, item]) => <button type="button" key={key} aria-pressed={scenario === key} onClick={() => setScenario(key as keyof typeof SCENARIOS)}>{item.label}</button>)}
    </div>
    <p className="fa-muted-text cross-asset-scenario-note" role="status">{SCENARIOS[scenario].note} 场景仅切换关注说明，三资产原值、基准和窗口不变。</p>
    </details>}
    <ResearchDetails label={canDraw ? "基准与口径" : "数据口径"}>
    {timing && <p className="fa-muted-text">{timing}</p>}
    <ul className="cross-asset-baselines" aria-label="三资产独立基准及绘图资格">
      {series.map(item => <li key={item.key}>
        <strong style={{ color: item.color }}>{item.label} · {item.key}</strong>
        <span>原始单位 {item.unit}{item.key === "DXY" ? "（指数点）" : item.key === "BRENT" ? "（美元／桶）" : "（美元／盎司）"}</span>
        <span>{item.baseline ? `独立基准 ${item.baseline.date}：${number(item.baseline.raw)} ${item.unit} = 坐标 100` : "独立基准不可用"}</span>
        <span title={item.reasonCode}>{item.points.length} 个合格点 · {item.reason}</span>
      </li>)}
    </ul>
    {canDraw && <ChartReadingGuide question="黄金、美元和 Brent 在所选窗口内各自的历史路径。"
      reference="每项以自己的首个合格原值为 100；基准日期可能不同，坐标指数只用于绘图。"
      interpretation="原值及单位各自保留；不比较绝对价格高低，不生成相关系数或交易方向。"
      limits={["缺数断开，日历未知或连线资格不通过只画独立点。事件并列并非市场变化的唯一原因，也不证明行情同步。", "行情日期保留源观测日口径；已知事件时刻转换为北京时间，日级事件只按已知事件日定位。"]} />}
    </ResearchDetails>
    <ResearchDetails label="原值与来源">
      <div className="cross-asset-table-scroll"><table><thead><tr><th>资产</th><th>观测日</th><th>原值／单位</th><th>坐标指数</th><th>来源／版本</th></tr></thead><tbody>
        {CROSS_ASSETS.flatMap(asset => series.find(item => item.key === asset.key)?.points.map(point => <tr key={`${asset.key}-${point.date}`}><td>{asset.label}</td><td>{point.date}</td><td>{number(point.raw)} {asset.unit}</td><td>{number(point.index)}</td><td>{point.source}<br />{point.version}</td></tr>) ?? [])}
      </tbody></table></div>
    </ResearchDetails>
    </div>
  </div>;
}
