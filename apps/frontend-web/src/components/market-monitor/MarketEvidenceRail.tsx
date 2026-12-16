import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { Jin10CalendarEvent, Jin10CalendarFreshness } from "@/hooks/useJin10Calendar";
import { formatDateTime } from "@/lib/date";
import { compareCalendarEventTime, formatCalendarEventTime } from "@/lib/calendarEventTime";
import type { MarketMonitorMetric, MarketMonitorSourceTraceItem } from "@/types/market-monitor";
import { findMetric } from "./format";
import { isDisplayable, sampleWindow } from "./marketMonitorQuality";

export function MarketEvidenceRail({ metrics, history, sourceTrace, events, generatedAt, status, freshness, isLoading, isError }: {
  metrics: MarketMonitorMetric[];
  history: MarketMonitorHistoryResponse | null;
  sourceTrace: MarketMonitorSourceTraceItem[];
  events: Jin10CalendarEvent[];
  generatedAt: string | null;
  status: string;
  freshness: Jin10CalendarFreshness | null;
  isLoading: boolean;
  isError: boolean;
}) {
  const core = ["XAUUSD", "DXY", "REAL_10Y", "US10Y"].map((key) => findMetric(metrics, key));
  const present = core.filter(isDisplayable);
  const window = sampleWindow(present);
  const upcoming = events.filter((event) => event.release_state === "upcoming")
    .sort(compareCalendarEventTime)[0];
  const calendarUnavailable = isError || status === "unavailable" || status === "error";
  const calendarStale = freshness?.is_stale === true || status === "stale";

  return <aside className="market-evidence-rail" aria-label="核验事项与数据覆盖">
    <section className="market-rail-section">
      <span className="market-rail-label">下一步核验</span>
      <h2>什么会影响当前判断？</h2>
      <ol className="market-rail-list">
        <li><strong>对齐观察窗口</strong><p>核对黄金、美元和利率的起止时点；同日读数不等于变化同窗。</p></li>
        <li><strong>确认价格响应</strong><p>结合价格自身的有效历史，检查宏观变化是否得到市场响应。</p></li>
        <li><strong>复核资金披露</strong><p>查看 GLD 的有效披露日和来源，缺报不能当作零变化。</p></li>
      </ol>
      <p className="market-rail-foot">以上是核验事项，不构成交易条件或方向。</p>
    </section>
    <section className="market-rail-section">
      <span className="market-rail-label">事件催化</span>
      <h2>{isLoading ? "正在读取事件" : calendarUnavailable ? "事件数据不可用" : upcoming ? upcoming.title : "暂无待公布事件"}</h2>
      {upcoming && !calendarUnavailable ? <div className="market-rail-event">
        <span>{calendarStale ? "日历已过期 · 仅供参考" : "日历标记为待公布"}</span>
        <strong>{formatCalendarEventTime(upcoming)}</strong>
        <p>前值 {upcoming.previous || "—"} · 预期 {upcoming.consensus || "—"} · 实际 {upcoming.actual || "—"}</p>
      </div> : <p className="market-rail-foot">{calendarUnavailable ? "日历接口未提供可用事件，无法确认下一催化。" : "当前返回窗口没有可识别的待公布事件。"}</p>}
      <p className="market-rail-foot">日历数据时点：{generatedAt ? formatDateTime(generatedAt) : "未提供"}</p>
      <a className="market-rail-link" href="#market-calendar">查看事件日历 →</a>
    </section>
    <section className="market-rail-section">
      <span className="market-rail-label">数据覆盖</span>
      <h2>来源、时间与资格分别看</h2>
      <dl className="market-rail-coverage">
        <div><dt>核心读数</dt><dd>{present.length} / 4 项有观测</dd></div>
        <div><dt>观测日期</dt><dd>{present.length ? window.text : "未提供"}</dd></div>
        <div><dt>历史序列</dt><dd>{history ? `${history.available_points} 个时间点${history.degraded ? " · 降级" : ""}` : "不可用"}</dd></div>
        <div><dt>来源记录</dt><dd>{sourceTrace.length ? `${sourceTrace.length} 条` : "未提供"}</dd></div>
      </dl>
      <p className="market-rail-foot">有观测和来源记录不等于实时或具备交易资格。</p>
    </section>
  </aside>;
}
