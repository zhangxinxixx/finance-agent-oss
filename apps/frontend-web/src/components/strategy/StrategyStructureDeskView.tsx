import { Fragment, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { TradingViewChart, type ChartPeriod } from "@/components/charts/TradingViewChart";
import type {
  XauusdStructureContextRole,
  XauusdStructureEvent,
  XauusdStructureFrame,
  XauusdStructureRead,
  XauusdStructureResearch,
} from "@/types/xauusd-structure";
import "@/styles/strategy-structure-reading.css";

const FRAME_ORDER = ["15m", "1h", "4h"] as const;
const CHART_PERIODS = ["5m", "15m", "1h", "4h"] as const;
const PAGE_SIZE = 12;
const CONTEXT_FIELDS = [
  ["macro", "宏观"],
  ["cme", "CME"],
  ["funding", "资金"],
] as const;

const FRESHNESS_TEXT: Record<string, string> = { fresh: "有效期内", stale: "已过期", missing: "缺失", historical: "历史" };
const DIRECTION_TEXT: Record<string, string> = { bullish: "向上", bearish: "向下" };
const TIMEFRAME_TEXT: Record<string, string> = { "5m": "5分钟", "15m": "15分钟", "1h": "1小时", "4h": "4小时" };
const TREND_TEXT: Record<string, string> = { bullish: "上行", bearish: "下行", unconfirmed: "待确认" };
const LINEAGE_TEXT: Record<string, string> = {
  "15m_follow_through": "15分钟跟随",
  "15m_break": "15分钟突破",
  independent_1h_swing: "独立1小时摆动",
};
const REASON_TEXT: Record<string, string> = {
  no_snapshot_at_or_before_event: "事件时点之前没有可核验快照",
  snapshot_store_unavailable: "快照库不可用",
};
const STATUS_TEXT: Record<string, string> = {
  available: "已入库",
  confirmed: "已确认",
  missing: "缺失",
  fresh: "新鲜",
  stale: "陈旧",
};

const beijingFormat = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Shanghai",
  hourCycle: "h23",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});
const levelFormat = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export interface StrategyStructureDeskViewProps {
  model: XauusdStructureRead | null;
  error: string | null;
  readFailed?: boolean;
  notice: string | null;
  retrying: string | null;
  onRefresh: () => void;
  onRetry: (eventId: string, evidenceHash?: string) => void;
  onReplay?: () => void;
  busy?: boolean;
  children?: ReactNode;
}

/** Prices shown here come from the selected observation. */
function formatLevel(value: number | null | undefined): { text: string; kind: "value" | "zero" | "missing" } {
  if (typeof value !== "number" || !Number.isFinite(value)) return { text: "缺失", kind: "missing" };
  if (value === 0) return { text: "0", kind: "zero" };
  return { text: levelFormat.format(value), kind: "value" };
}

function formatBeijing(iso: string | null | undefined, mode: "compact" | "full" = "compact"): string {
  if (!iso) return "缺失";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const parts = beijingFormat.formatToParts(date);
  const pick = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value ?? "";
  const day = `${pick("year")}-${pick("month")}-${pick("day")}`;
  const clock = `${pick("hour")}:${pick("minute")}`;
  return mode === "full" ? `${day} ${clock}:${pick("second")}` : `${pick("month")}-${pick("day")} ${clock}`;
}

function timeValue(iso: string | null | undefined): number {
  if (!iso) return Number.NEGATIVE_INFINITY;
  const value = Date.parse(iso);
  return Number.isNaN(value) ? Number.NEGATIVE_INFINITY : value;
}

function named(map: Record<string, string>, value: string | null | undefined, empty = "缺失"): string {
  if (!value) return empty;
  return map[value] ?? value;
}

function eventTone(event: XauusdStructureEvent) {
  if (event.kind === "failed_break_15m") return "warning";
  if (event.direction === "bullish") return "support";
  if (event.direction === "bearish") return "pressure";
  return "neutral";
}

const eventNames: Record<string, { bullish: string; bearish: string }> = {
  confirmation_1h: { bullish: "突破小时级前高", bearish: "跌破小时级前低" },
  breakout_15m: { bullish: "短线突破前高", bearish: "短线跌破前低" },
  failed_break_15m: { bullish: "跌回原突破位下方", bearish: "收回原跌破位上方" },
  reclaim_15m: { bullish: "重新站上突破位", bearish: "再次跌破结构位" },
  retest_hold_15m: { bullish: "回踩守住结构位", bearish: "反弹受阻于结构位" },
};

function eventName(event: XauusdStructureEvent) {
  const names = eventNames[event.kind];
  return names && (event.direction === "bullish" || event.direction === "bearish")
    ? names[event.direction]
    : event.kind_label;
}

function orderedEvents(events: readonly XauusdStructureEvent[]): XauusdStructureEvent[] {
  return [...events].sort((left, right) => {
    const byClose = timeValue(right.event_close_time) - timeValue(left.event_close_time);
    if (byClose) return byClose;
    const byAvailable = timeValue(right.available_at) - timeValue(left.available_at);
    if (byAvailable) return byAvailable;
    return left.event_id < right.event_id ? -1 : left.event_id > right.event_id ? 1 : 0;
  });
}

function proseReason(reason: string, stanceLabel: string): string | null {
  const text = reason.trim();
  if (!text || text === stanceLabel || /^[a-z0-9_]+$/.test(text)) return null;
  return text;
}

function researchBody(research: XauusdStructureResearch): string {
  if (research.status === "completed") return research.interpretation?.trim() || "解读已完成，但没有留下正文。";
  if (research.status === "failed") {
    const reasons: Record<string, string> = { gateway_unavailable: "模型服务不可用", interpretation_stalled: "解读任务未在时限内完成" };
    return research.failure_reason ? `解读失败 · ${named(reasons, research.failure_reason)}` : "解读失败。";
  }
  if (research.status === "running") return "解读进行中。";
  if (research.status === "not_yet_available") return "回放截止时，这条事件的解读尚未完成。";
  if (research.status === "missing") return "这条事件还没有模型解释。";
  return `解读状态：${research.status}`;
}

function contextLine(role: XauusdStructureContextRole | undefined): string {
  const status = role?.status;
  if (role?.reason === "context_not_recorded") return "这条事件尚未保存该项研究依据";
  const label = named({ ...FRESHNESS_TEXT, available: "可核验", not_verifiable: "已入库，质量待核验" }, status);
  if ((status === "available" || status === "not_verifiable") && role) {
    const stamp = role.available_at ?? role.persisted_at;
    return [label, role.snapshot_id, stamp && `${formatBeijing(stamp, "full")} 北京`].filter(Boolean).join(" · ");
  }
  if (!role?.reason) return label;
  return `${label} · ${REASON_TEXT[role.reason] ?? role.reason}`;
}

export function StrategyStructureDeskView({
  model,
  error,
  readFailed = false,
  notice,
  retrying,
  onRefresh,
  onRetry,
  onReplay,
  busy = false,
  children,
}: StrategyStructureDeskViewProps) {
  const labelId = useId();
  const chartId = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const [chartOpen, setChartOpen] = useState(false);
  const [period, setPeriod] = useState<ChartPeriod>("15m");
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [pin, setPin] = useState<{ id: string; hash: string } | null>(null);

  const events = useMemo(() => orderedEvents(model?.events ?? []), [model]);
  const active = pin ? events.find((event) => event.event_id === pin.id) ?? null : null;
  const showingChart = chartOpen && !pin;
  const evidenceChanged = Boolean(active && pin && pin.hash !== active.evidence_hash);
  const visible = events.slice(0, pageSize);
  const activeIsVisible = active ? visible.some((event) => event.event_id === active.event_id) : false;

  function selectEvent(event: XauusdStructureEvent, focus = false) {
    setPin({ id: event.event_id, hash: event.evidence_hash });
    if (!focus) return;
    requestAnimationFrame(() => {
      const node = document.getElementById(`${labelId}-event-${event.event_id}`);
      const list = listRef.current;
      if (!list || !node) return;
      node.focus({ preventScroll: true });
      const bounds = list.getBoundingClientRect();
      const option = node.getBoundingClientRect();
      if (option.top < bounds.top) list.scrollTop += option.top - bounds.top;
      else if (option.bottom > bounds.bottom) list.scrollTop += option.bottom - bounds.bottom;
    });
  }

  function onListKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!visible.length) return;
    const found = visible.findIndex((item) => item.event_id === active?.event_id);
    const current = found < 0 ? -1 : found;
    const nextIndex = event.key === "ArrowDown" ? Math.min(visible.length - 1, current + 1)
      : event.key === "ArrowUp" ? Math.max(0, current < 0 ? 0 : current - 1)
        : event.key === "Home" ? 0
          : event.key === "End" ? visible.length - 1
            : null;
    if (nextIndex === null) return;
    event.preventDefault();
    const next = visible[nextIndex];
    if (next) selectEvent(next, true);
  }

  const eventList = model ? (
    <>
      <h3>事件回放 <span>按收盘时间 · 北京</span></h3>
      {events.length === 0 ? <p>暂无已记录的结构事件。</p> : (
        <>
          <div
            ref={listRef}
            className="structure-reading-options"
            role="listbox"
            aria-label="结构事件，最近在前"
            onKeyDown={onListKeyDown}
          >
            {visible.map((event) => {
              const level = formatLevel(event.swing_price);
              const selected = event.event_id === active?.event_id;
              const tabbed = selected || (!activeIsVisible && event.event_id === visible[0]?.event_id);
              return (
                <div
                  key={event.event_id}
                  id={`${labelId}-event-${event.event_id}`}
                  role="option"
                  aria-selected={selected}
                  tabIndex={tabbed ? 0 : -1}
                  className="structure-reading-option"
                  onClick={() => selectEvent(event)}
                  onKeyDown={(keyEvent) => {
                    if (keyEvent.key !== "Enter" && keyEvent.key !== " ") return;
                    keyEvent.preventDefault();
                    selectEvent(event);
                  }}
                >
                  <span className="structure-reading-option-meta">
                    <time dateTime={event.event_close_time}>{formatBeijing(event.event_close_time)}</time>
                    <span>{event.timeframe}</span>
                  </span>
                  <b>{eventName(event)}</b>
                  <span className={`structure-reading-option-level is-${level.kind}`} title="结构位">
                    {level.text}{level.kind === "zero" ? <small>零值</small> : null}
                  </span>
                </div>
              );
            })}
          </div>
          {active && !activeIsVisible ? <p>正在阅读的事件还在更早的记录里。</p> : null}
          {events.length > visible.length ? (
            <button type="button" className="structure-reading-more" onClick={() => setPageSize((size) => Math.min(events.length, size + PAGE_SIZE))}>
              显示更多（还有 {events.length - visible.length} 条）
            </button>
          ) : null}
          {pageSize > PAGE_SIZE ? (
            <button type="button" className="structure-reading-more" onClick={() => setPageSize(PAGE_SIZE)}>收起较早记录</button>
          ) : null}
        </>
      )}
    </>
  ) : null;

  return (
    <section
      className="structure-reading"
      aria-label="看盘与分析"
      aria-busy={busy || retrying !== null}
      data-entry-permission={model ? String(model.entry_permission) : undefined}
      data-formal-qualification={model?.formal_qualification}
      data-same-source={model?.chart_boundary ? String(model.chart_boundary.same_source) : undefined}
      data-same-clock={model?.chart_boundary ? String(model.chart_boundary.same_clock) : undefined}
      data-freshness={model?.freshness}
    >
      <header className="structure-reading-bar">
        <div className="structure-reading-identity">
          <h2 id={labelId}>黄金盘面</h2>
          <span>XAUUSD</span>
          {!pin && <div className="v338-home-view-switch" role="group" aria-label="工作区周期">
            {CHART_PERIODS.map((value) => (
              <button key={value} type="button" className={value === period ? "active" : undefined} aria-pressed={value === period}
                onClick={() => { setPeriod(value); if (value === "5m") setChartOpen(true); }}>{value}</button>
            ))}
          </div>}
        </div>
        <div className="structure-reading-actions">
          {pin ? <button type="button" className="structure-reading-chart-toggle" onClick={() => setPin(null)}>返回当前盘面</button> : <button
            type="button"
            className="structure-reading-chart-toggle"
            aria-pressed={chartOpen}
            aria-controls={chartOpen ? chartId : undefined}
            aria-labelledby={`${labelId}-chart-label`}
            onClick={() => setChartOpen((open) => !open)}
          >
            <span id={`${labelId}-chart-label`}>{chartOpen ? "收起看盘" : "TradingView 看盘"}</span>
          </button>}
          {onReplay ? (
            <button type="button" className="structure-reading-replay" disabled={!model || busy || retrying !== null} onClick={onReplay}>
              重算已存 K 线
            </button>
          ) : null}
          <button type="button" className="structure-reading-refresh" disabled={busy} onClick={onRefresh}>刷新读数</button>
        </div>
      </header>

      {error ? <p className="structure-reading-alert" role="alert">{error}</p> : null}
      {notice ? <p className="structure-reading-status" role="status">{notice}</p> : null}
      {pin && !active ? (
        <div className="structure-reading-status" role="status">
          <p>所选事件已离开这次返回的历史范围。可选择其他记录，或返回当前盘面。</p>
        </div>
      ) : null}
      {evidenceChanged ? (
        <div className="structure-reading-status" role="status">
          <p>这条事件的证据已更新，下面是当前版本。</p>
          <button type="button" onClick={() => active && setPin({ id: active.event_id, hash: active.evidence_hash })}>按新版本阅读</button>
        </div>
      ) : null}
      {!model && !error ? <p className="structure-reading-status" role="status">正在读取已入库的结构资料。</p> : null}

      {model ? (
        <div className={showingChart ? "structure-reading-sheet is-chart" : "structure-reading-sheet"}>
          <div className="structure-reading-log">
            {showingChart ? (
              <>
                <div className="structure-reading-chart" id={chartId}>
                  <TradingViewChart height={440} period={period} />
                </div>
                <details className="structure-reading-pick">
                  <summary>查看历史结构事件</summary>
                  {eventList}
                </details>
              </>
            ) : eventList}
          </div>

          <div className="structure-reading-main">
            {pin && active ? (
              <EventReading
                event={active}
                pending={retrying === active.event_id || retrying === active.evidence_hash}
                blocked={busy || evidenceChanged || (retrying !== null && retrying !== active.event_id && retrying !== active.evidence_hash)}
                onRetry={onRetry}
              />
            ) : null}
            {!pin && <>
              <CurrentReading model={model} period={period} readError={readFailed} events={events}
                onReview={selectEvent} onRetry={onRetry} retrying={retrying} busy={busy}>
                {!model.historical_review && model.view !== "historical" && children}
              </CurrentReading>
              <details className="structure-reading-frame-detail">
                <summary>各周期收盘记录 <span>15m / 1h / 4h</span></summary>
                <FrameStrip model={model} />
              </details>
            </>}
            <Trace model={model} event={active} />
          </div>
        </div>
      ) : null}
    </section>
  );
}

const STANCE_WATCH: Record<string, string> = {
  no_15m_swing_break: "等待 15 分钟收盘越过已经确认的前高或前低。",
  breakout_15m: "观察下一次回踩时，15 分钟收盘能否守住突破位。",
  reclaim_15m: "价格已收回原结构位，继续观察下一根 15 分钟收盘能否守住。",
  failed_break_15m: "收盘已回到原区间，等待价格重新收回突破位。",
  retest_hold_15m: "回踩后收盘守住了结构位，继续核对正式策略条件。",
};

function currentConclusion(model: XauusdStructureRead, period: ChartPeriod, readError: boolean) {
  const label = TIMEFRAME_TEXT[period];
  const frame = model.timeframes?.[period];
  if (period === "5m") return ["5 分钟仅供看盘", "系统从 15 分钟收盘开始识别结构。切换到 15m 可查看系统研判。"];
  if (readError) return ["当前读数待核验", "刷新读数成功后恢复当前研判。"];
  if (model.reason === "structure_store_unavailable") return ["无法读取结构研究", "暂时无法访问已保存的研究结果，请刷新读数。"];
  if (model.reason === "no_persisted_structure") return ["还没有结构研究结果", "若已有行情入库，可点击「重算已存 K 线」生成首份研判。"];
  if (model.historical_review || model.view === "historical") return ["历史时点回放", "这里只展示回放截止时已可见的行情。"];
  if (!frame?.latest_close || frame.freshness === "missing") return [`缺少${label}收盘记录`, "等待该周期行情入库后重算。"];
  if (frame.freshness === "stale") return [`等待新的${label}收盘`, model.collection_window_open === false
    ? "当前不在系统的黄金行情采集时段，以下保留上一时段的最后收盘。"
    : "最近的已收盘 K 线已过有效期，等待新收盘入库后再评估。"];
  if (frame.freshness !== "fresh") return ["当前行情待核验", "尚无可核验的新鲜度。"];
  if (period === "15m") return [model.stance_label, STANCE_WATCH[model.reason] || proseReason(model.reason ?? "", model.stance_label ?? "")];
  if (period === "1h") {
    const higher = model.higher_timeframe;
    if (higher?.status === "confirmed" && higher.bar_close_time && timeValue(higher.bar_close_time) === timeValue(frame.latest_close)) {
      return [higher.direction === "bullish" ? "小时收盘突破前高" : higher.direction === "bearish" ? "小时收盘跌破前低" : "小时结构已确认", "小时确认使用本周期已确认的摆动点。"];
    }
    return ["等待新的小时突破", "观察小时收盘能否越过已确认的小时摆动点。"];
  }
  const background = model.background_4h;
  if (!background || background.status !== "available") return ["4 小时结构尚未确认", "等待已收盘的 4 小时 K 线形成可确认的摆动。"];
  return [`4 小时结构${named(TREND_TEXT, background.trend, "待确认")}`, "该周期用于观察大级别背景。短线突破和回踩可在 15m 查看。"];
}

function CurrentReading({ model, period, readError, events, onReview, onRetry, retrying, busy, children }: {
  model: XauusdStructureRead;
  period: ChartPeriod;
  readError: boolean;
  events: XauusdStructureEvent[];
  onReview: (event: XauusdStructureEvent) => void;
  onRetry: StrategyStructureDeskViewProps["onRetry"];
  retrying: string | null;
  busy: boolean;
  children?: ReactNode;
}) {
  const frame = model.timeframes?.[period];
  const close = formatLevel(frame?.latest_close_price);
  const source = model.source_family === "twelvedata_xauusd" ? "Twelve Data · XAU/USD" : model.source_family;
  const [title, next] = currentConclusion(model, period, readError);
  const current = !readError && !model.historical_review && model.view !== "historical" && frame?.freshness === "fresh";
  const latestClose = timeValue(frame?.latest_close);
  const periodEvents = events.filter(event => event.timeframe === period && event.source === frame?.source && timeValue(event.event_close_time) <= latestClose);
  const boundEvent = period === "15m" ? periodEvents.find(event => event.event_id === frame?.stance_event_id) : undefined;
  const basis = current ? boundEvent : undefined;
  const recent = boundEvent ?? periodEvents[0];
  const swing = current && period === "4h" ? model.background_4h?.latest_swing : null;
  let lastStructure: string | null = null;
  if (frame?.freshness === "stale" && !readError) {
    if (period === "15m") lastStructure = [model.structure_stance_label, boundEvent && `结构位 ${formatLevel(boundEvent.swing_price).text}`].filter(Boolean).join(" · ");
    if (period === "4h" && model.background_4h?.status === "available") lastStructure = named(TREND_TEXT, model.background_4h.trend);
  }
  return (
    <article className="structure-reading-event" aria-label="当前盘面研判" data-period={period}>
      <p className="structure-reading-kicker">{model.historical_review ? "回放读数" : "盘面研判"} · {TIMEFRAME_TEXT[period]}{period !== "5m" && ` · ${source}`}</p>
      <h3>{title}</h3>
      {next && <p className="structure-reading-interpretation">{next}</p>}
      {period !== "5m" && <>
        <dl className="structure-reading-values">
          <div>
            <dt>{TIMEFRAME_TEXT[period]}最后收盘 · 美元/盎司</dt>
            <dd className={`structure-reading-level is-${close.kind}`} title={frame?.latest_close_price?.toString()}>{close.kind === "missing" ? "收盘价未提供" : close.text}</dd>
          </div>
          {basis && <div><dt>本次研判的结构位</dt><dd className="structure-reading-level">{formatLevel(basis.swing_price).text}</dd></div>}
          {swing?.price != null && <div><dt>最近确认的摆动{named({ high: "高点", low: "低点" }, swing.side, "点")}</dt><dd className="structure-reading-level">{formatLevel(swing.price).text}</dd></div>}
        </dl>
        <p className="structure-reading-event-time">
          {frame?.latest_close ? <time dateTime={frame.latest_close}>{formatBeijing(frame.latest_close, "full")} 北京收盘</time> : "尚无收盘时间"}
        </p>
        {lastStructure && <p className="structure-reading-interpretation">上次扫描的结构 · {lastStructure}</p>}
        {basis?.reversal_conditions?.length ? <p className="structure-reading-interpretation">{basis.reversal_conditions.join(" ")}</p> : null}
      </>}
      {children}
      {recent && <>
        <h4>{basis ? "研判依据" : "历史事件"} · {TIMEFRAME_TEXT[period]}</h4>
        <button type="button" className="structure-reading-source-link" onClick={() => onReview(recent)}>
          {formatBeijing(recent.event_close_time)} {eventName(recent)} · 查看依据 →
        </button>
        <EventNote event={recent} pending={retrying === recent.event_id} blocked={busy || Boolean(retrying) || readError} onRetry={onRetry} />
      </>}
    </article>
  );
}

function FrameStrip({ model }: { model: XauusdStructureRead }) {
  const showBars = FRAME_ORDER.some((timeframe) => model.timeframes?.[timeframe]?.bar_count !== undefined);
  const stance = model.structure_stance_label && model.structure_stance_label !== model.stance_label
    ? `${model.stance_label} · 结构 ${model.structure_stance_label}`
    : model.stance_label;
  const reason = proseReason(model.reason ?? "", model.stance_label ?? "");
  const higher = higherSummary(model);
  const background = backgroundSummary(model.timeframes?.["4h"], model.background_4h);
  return (
    <div className="structure-reading-frames">
      <p><span>15 分钟扫描记录</span> {stance || "缺失"}{reason ? ` · ${reason}` : ""}</p>
      <table aria-label="各周期状态">
        <thead>
          <tr>
            <th scope="col">周期</th>
            <th scope="col">新鲜度</th>
            <th scope="col">最近收盘</th>
            {showBars ? <th scope="col">根数</th> : null}
          </tr>
        </thead>
        <tbody>
          {FRAME_ORDER.map((timeframe) => {
            const frame = model.timeframes?.[timeframe];
            if (!frame) {
              return <tr key={timeframe}><th scope="row">{timeframe}</th><td colSpan={showBars ? 3 : 2}>缺失</td></tr>;
            }
            const freshness = named(FRESHNESS_TEXT, frame.freshness);
            return (
              <tr key={timeframe}>
                <th scope="row">{timeframe}</th>
                <td className={frame.freshness === "stale" ? "is-stale" : frame.freshness === "fresh" ? "is-fresh" : "is-missing"}>
                  {freshness}{frame.status && frame.status !== frame.freshness && frame.status !== "available" ? ` · ${named(STATUS_TEXT, frame.status)}` : ""}
                </td>
                <td>{frame.latest_close ? formatBeijing(frame.latest_close, "full") : "无已入库收盘"}</td>
                {showBars ? <td>{barCount(frame)}</td> : null}
              </tr>
            );
          })}
        </tbody>
      </table>
      {higher ? <p>小时结构 {higher}</p> : null}
      {background ? <p>4小时背景 {background}</p> : null}
    </div>
  );
}

function barCount(frame: XauusdStructureFrame): string {
  if (frame.bar_count === undefined) return "未提供";
  if (frame.bar_count === 0) return "0（零值）";
  return String(frame.bar_count);
}

function higherSummary(model: XauusdStructureRead): string | null {
  const higher = model.higher_timeframe;
  if (!higher) return null;
  const parts: string[] = [];
  if (higher.status) parts.push(named(STATUS_TEXT, higher.status));
  if (higher.direction) parts.push(named(DIRECTION_TEXT, higher.direction, higher.direction));
  if (typeof higher.swing_price === "number") {
    const level = formatLevel(higher.swing_price);
    parts.push(level.kind === "zero" ? "结构位 0（零值）" : `结构位 ${level.text}`);
  } else if (higher.swing_price === null) parts.push("结构位缺失");
  if (higher.follows_15m === false) parts.push("不跟随15分钟");
  if (higher.follows_15m === true) parts.push("跟随15分钟");
  if (higher.bar_close_time) parts.push(`收盘 ${formatBeijing(higher.bar_close_time)}`);
  return parts.length ? parts.join(" · ") : null;
}

function backgroundSummary(
  frame: XauusdStructureFrame | undefined,
  background: XauusdStructureRead["background_4h"] | undefined,
): string | null {
  if (!background) return null;
  const parts: string[] = [];
  if (background.status && background.status !== frame?.freshness && background.status !== frame?.status) {
    parts.push(named(STATUS_TEXT, background.status));
  }
  if (background.trend) parts.push(named(DIRECTION_TEXT, background.trend, background.trend));
  if (background.reason) parts.push(background.reason);
  return parts.length ? parts.join(" · ") : null;
}

function EventReading({
  event,
  pending,
  blocked,
  onRetry,
}: {
  event: XauusdStructureEvent;
  pending: boolean;
  blocked: boolean;
  onRetry: (eventId: string, evidenceHash?: string) => void;
}) {
  const level = formatLevel(event.swing_price);
  const close = formatLevel(event.close_price);
  const triggerBasis = (event.trigger_basis ?? "").trim();
  const conditions = (event.reversal_conditions ?? []).map((item) => item.trim()).filter(Boolean);
  const uniqueConditions = conditions.filter((item) => item !== triggerBasis);
  return (
    <article
      className="structure-reading-event"
      data-tone={eventTone(event)}
      data-historical="true"
      data-research-status={event.research?.status}
      aria-live="polite"
      aria-label="所选事件"
    >
      <p className="structure-reading-kicker">历史事件回放 · {event.source}</p>
      <h3>{eventName(event)}</h3>
      <p className="structure-reading-event-time">
        {named(TIMEFRAME_TEXT, event.timeframe, event.timeframe || "周期缺失")}
        {" · 收盘 "}<time dateTime={event.event_close_time}>{formatBeijing(event.event_close_time)}</time>
        {" · 入库 "}<time dateTime={event.available_at}>{formatBeijing(event.available_at)}</time>{" 北京"}
      </p>
      <dl className="structure-reading-values">
        <div>
          <dt>结构位 · 美元/盎司</dt>
          <dd className={`structure-reading-level is-${level.kind}`}>
            {level.text}{level.kind === "zero" ? <small>零值</small> : null}
          </dd>
        </div>
        <div>
          <dt>当时收盘 · 美元/盎司</dt>
          <dd className={`structure-reading-close is-${close.kind}`}>{close.text}</dd>
        </div>
      </dl>
      {triggerBasis && <><h4>触发依据</h4><p className="structure-reading-interpretation">{event.trigger_basis}</p></>}
      <h4>当时的改判条件</h4>
      <div className="structure-reading-change">
        {uniqueConditions.length === 0
          ? <p>{conditions.length ? "改判条件与触发说明相同。" : "这次事件没有给出改判条件。"}</p>
          : uniqueConditions.map((condition, index) => <p key={`${index}-${condition}`}>{condition}</p>)}
      </div>
      <h4>模型解释</h4>
      <EventNote event={event} pending={pending} blocked={blocked} onRetry={onRetry} />
      <p className="structure-reading-event-time">该事件仅供复盘，当时的交易资格须由正式策略核验。</p>
    </article>
  );
}

function EventNote({ event, pending, blocked, onRetry }: {
  event: XauusdStructureEvent;
  pending: boolean;
  blocked: boolean;
  onRetry: StrategyStructureDeskViewProps["onRetry"];
}) {
  const research = event.research;
  if (!research) return null;
  return (
    <>
      <p className="structure-reading-interpretation">{researchBody(research)}</p>
      {research.finished_at || research.requested_at ? (
        <p className="structure-reading-interpretation-time">
          {research.finished_at ? `${research.status === "failed" ? "失败" : "完成"} ${formatBeijing(research.finished_at, "full")} 北京` : `提交 ${formatBeijing(research.requested_at, "full")} 北京`}
        </p>
      ) : null}
      {(research.status === "missing" || research.status === "failed") && research.retryable !== false ? (
        <button
          type="button"
          className="structure-reading-retry"
          disabled={pending || blocked}
          onClick={() => onRetry(event.event_id, event.evidence_hash)}
        >
          {pending ? "正在处理解读" : research.status === "failed" ? "重试这条解读" : "生成这条事件的解读"}
        </button>
      ) : null}
    </>
  );
}

function Trace({ model, event }: { model: XauusdStructureRead; event: XauusdStructureEvent | null }) {
  const code = /^[a-z0-9_]+$/.test((model.reason ?? "").trim()) ? model.reason.trim() : "";
  const chartProviderSymbol = [model.chart_boundary?.chart_provider, model.chart_boundary?.chart_symbol].filter(Boolean).join(" ");
  return (
    <details className="structure-reading-trace">
      <summary>来源、证据与诊断</summary>
      <dl>
        {model.qualification_note ? <><dt>资格说明</dt><dd>{model.qualification_note}</dd></> : null}
        <dt>系统来源</dt><dd>{model.source_family || "缺失"}</dd>
        <dt>外部图表</dt><dd>{chartProviderSymbol || "缺失"}</dd>
        <dt>看盘周期</dt><dd className="structure-reading-periods">{CHART_PERIODS.map(period => <span key={period}>{period}</span>)}</dd>
        <dt>边界</dt><dd>{model.chart_boundary?.note || "缺失"}</dd>
        <dt>观察时点</dt><dd>{formatBeijing(model.as_of, "full")} 北京</dd>
        <dt>扫描时间</dt><dd>{formatBeijing(model.scanned_at, "full")} 北京</dd>
        {code ? <><dt>状态代码</dt><dd>{code}</dd></> : null}
        {FRAME_ORDER.map((timeframe) => {
          const frame = model.timeframes?.[timeframe];
          return (
            <Fragment key={timeframe}>
              <dt>{timeframe} 来源</dt>
              <dd>{frame?.source ?? "缺失"} · {named(FRESHNESS_TEXT, frame?.freshness)} · {frame?.latest_close ? formatBeijing(frame.latest_close, "full") : "无已入库收盘"} · 收盘原值 {frame?.latest_close_price ?? "未提供"}</dd>
            </Fragment>
          );
        })}
        {event ? <EventTrace event={event} /> : null}
      </dl>
    </details>
  );
}

function EventTrace({ event }: { event: XauusdStructureEvent }) {
  const research = event.research;
  const versions = event.evidence_versions ?? [];
  return (
    <>
      <dt>结构位 / 收盘原值</dt><dd>{event.swing_price ?? "缺失"} / {event.close_price ?? "缺失"}</dd>
      <dt>事件来源</dt><dd>{event.source || "缺失"}</dd>
      <dt>谱系</dt><dd>{named(LINEAGE_TEXT, event.lineage, event.lineage || "缺失")}</dd>
      <dt>摆动开始</dt><dd>{formatBeijing(event.swing_open_time, "full")} 北京</dd>
      <dt>事件开盘</dt><dd>{formatBeijing(event.event_open_time, "full")} 北京</dd>
      <dt>系统入库</dt><dd>{formatBeijing(event.available_at, "full")} 北京</dd>
      <dt>证据</dt>
      <dd>第 {event.evidence_version} 版 · <code>{event.evidence_hash || "缺失"}</code>{versions.length > 0 ? ` · 共 ${versions.length} 版` : ""}</dd>
      {CONTEXT_FIELDS.map(([key, label]) => (
        <Fragment key={key}>
          <dt>{label}</dt>
          <dd>{contextLine(research?.context?.[key])}</dd>
        </Fragment>
      ))}
      <dt>模型诊断</dt>
      <dd>
        {research
          ? <>
              {named({ completed: "已完成", failed: "失败", missing: "尚未解读", running: "进行中" }, research.status, research.status || "缺失")}
              {research.provider ? ` · ${research.provider}` : ""}
              {research.prompt_version ? ` · ${research.prompt_version}` : ""}
            </>
          : "缺失"}
      </dd>
      {versions.map((version) => {
        const repeated = version.research?.interpretation && version.research.interpretation === research?.interpretation;
        return (
          <Fragment key={`${version.evidence_version}-${version.evidence_hash}`}>
            <dt>v{version.evidence_version}</dt>
            <dd>
              {version.research ? named({ completed: "已完成", failed: "失败", missing: "尚未解读", running: "进行中" }, version.research.status, version.research.status) : "缺失"}
              {" · "}
              <code>{version.evidence_hash}</code>
              {version.available_at ? ` · ${formatBeijing(version.available_at, "full")}` : ""}
              {version.research?.interpretation && !repeated ? <span>{version.research.interpretation}</span> : null}
            </dd>
          </Fragment>
        );
      })}
    </>
  );
}
