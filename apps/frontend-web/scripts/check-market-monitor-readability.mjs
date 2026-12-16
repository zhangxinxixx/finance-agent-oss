import assert from "node:assert/strict";
import { QueryClient } from "@tanstack/react-query";
import { loader, React, renderToStaticMarkup, hookRunner, tick } from "./strategy-test-harness.mjs";

const load = loader({
  "react-router-dom": { Link: ({ to, children }) => React.createElement("a", { href: to }, children), useNavigate: () => () => undefined },
  "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } },
});
const q = load("@/components/market-monitor/marketMonitorQuality");
const { Heatmap } = load("@/components/market-monitor/Heatmap");
const { HEATMAP_GROUPS } = load("@/components/market-monitor/heatmapModel");
const { PricingChainVerdict, CrossAssetVerdict, OverviewVerdict, CalendarHighlights, calendarSurprise } = load("@/components/market-monitor/MarketMonitorVerdicts");
const { MarketPriceCards } = load("@/components/market-monitor/MarketPriceCards");
const { MarketEvidenceTable } = load("@/components/market-monitor/MarketEvidenceTable");
const { YieldObservations, MarketEvidenceVisuals } = load("@/components/market-monitor/MarketEvidenceVisuals");
const { MarketEvidenceRail } = load("@/components/market-monitor/MarketEvidenceRail");
const { FactorPanel, PricingChainDiagnosticsPanel } = load("@/components/market-monitor/FactorPanel");

const metric = (key, over = {}) => ({
  key, label: key, group: "rates", latest_date: "2026-10-19", latest_value: 1, unit: "%",
  one_week_change: 0.1, one_month_change: 0.2, status: "ok", interpretation: "", ...over,
});

// The page model preserves loading, partial evidence, and failed-refresh states.
const { buildMarketMonitorPageModel } = load("@/components/market-monitor/marketMonitorPageModel");
const pageState = (over = {}) => buildMarketMonitorPageModel({
  data: null, history: null, isLoading: false, isRefreshing: false, isError: false, ...over,
});
assert.equal(pageState().pageStatus, "unavailable");
assert.equal(pageState({ isLoading: true }).pageStatus, "info");
assert.equal(pageState({ isLoading: true, isError: true }).pageStatus, "error");
const priorSnapshot = Object.freeze({ metrics: Object.freeze([Object.freeze(metric("XAUUSD"))]), source: "api" });
const refreshingPage = pageState({ data: priorSnapshot, isRefreshing: true });
assert.equal(refreshingPage.snapshot, priorSnapshot);
assert.equal(refreshingPage.metrics, priorSnapshot.metrics);
assert.equal(refreshingPage.hasExistingResult, true);
assert.equal(refreshingPage.pageStatusLabel, "上次读取：观测可用，驱动待确认");
const failedRefresh = pageState({ data: priorSnapshot, isError: true });
assert.equal(failedRefresh.hasExistingResult, true);
assert.equal(failedRefresh.pageStatusLabel, "观测读取失败");
assert.equal(failedRefresh.metrics[0].latest_value, 1);
assert.equal(pageState({ data: { metrics: [metric("REAL_10Y", { status: "warn" })] } }).pageStatus, "warn");
assert.equal(pageState({ data: { metrics: [metric("REAL_10Y", { status: "error" })] } }).pageStatus, "error");
const historyOnly = pageState({ data: {}, history: { series: [{ date: "2026-10-19", XAUUSD: 1 }] } });
assert.equal(historyOnly.hasExistingResult, true);
assert.equal(historyOnly.pageStatus, "unavailable", "历史点不能冒充当前指标可用");
const malformed = pageState({ data: { metrics: {}, source_trace: null, market_regimes: null } });
assert.ok(Array.isArray(malformed.metrics));
assert.equal(malformed.metrics.length, 0);
assert.ok(Array.isArray(malformed.sourceTrace));
assert.equal(malformed.sourceTrace.length, 0);
assert.deepEqual(Object.keys(malformed.marketRegimes), []);

const evidence = renderToStaticMarkup(React.createElement(MarketEvidenceTable, { metrics: [
  metric("XAUUSD", { unit: "USD/oz", one_week_change: null }),
  metric("DXY", { status: "unavailable", latest_value: 99, one_week_change: 1 }),
  metric("REAL_10Y", { status: "warn", one_week_change: -0.1 }),
], sourceTrace: [] }));
assert.match(evidence, /现货黄金[\s\S]*未提供/, "缺失周变化不能显示为零");
assert.doesNotMatch(evidence, />99</, "不可用指标不展示残留数值");
assert.match(evidence, /-0\.1 百分点[\s\S]*需关注/, "降级状态和变化单位必须保留");
assert.match(evidence, /不同来源的变化窗口可能不一致/);
const changes = renderToStaticMarkup(React.createElement(MarketEvidenceVisuals, { metrics: [metric("XAUUSD", { one_week_change: null }), metric("DXY", { status: "unavailable", one_week_change: 8 })], history: null, timeframe: "1M", onTimeframeChange: () => {} }));
assert.match(changes, /周变化未提供/);
assert.doesNotMatch(changes, /\+8 点/, "不可用指标的残留变化不能显示");
assert.match(changes, /未提供统一起止时间/);

const yieldView = (metrics) => renderToStaticMarkup(React.createElement(YieldObservations, { metrics }));
const rates = [metric("US02Y"), metric("US10Y", { latest_value: 2 }), metric("US30Y", { latest_value: 3 })];
assert.match(yieldView(rates), /<polyline/, "同日完整期限可以连线");
assert.doesNotMatch(yieldView([rates[0], rates[2]]), /<polyline/, "缺少中间期限不得连接");
assert.doesNotMatch(yieldView([rates[0], rates[1], metric("US30Y", { latest_date: "2026-10-20" })]), /<polyline/, "异日观测不得连接");
assert.doesNotMatch(yieldView([metric("US02Y", { unit: "unknown" })]), /<circle/, "单位未知不得绘制为百分比");
const rail = renderToStaticMarkup(React.createElement(MarketEvidenceRail, { metrics: [], history: null, sourceTrace: [], events: [], generatedAt: null, status: "unavailable", freshness: null, isLoading: false, isError: false, onCalendar: () => {} }));
assert.match(rail, /事件数据不可用/);
assert.match(rail, /0 \/ 4 项有观测/);
assert.doesNotMatch(rail, /暂无待公布事件/, "不可用不能被展示成没有事件");
const factorRows = renderToStaticMarkup(React.createElement(FactorPanel, { metrics: [
  metric("US10Y", { one_week_change: -0.1 }),
  metric("DXY", { status: "unavailable", latest_value: 999, one_week_change: 8 }),
] }));
assert.match(factorRows, /周变化 -0\.1 百分点/);
assert.doesNotMatch(factorRows, />999<|周变化 \+8/, "不可用因子不展示残留数值或变化");
assert.match(factorRows, /0\/1 有观测/);
const diagnosticsEmpty = renderToStaticMarkup(React.createElement(PricingChainDiagnosticsPanel, { metrics: [] }));
assert.doesNotMatch(diagnosticsEmpty, /主要指标数据完整/);

// --- quality gates
assert.equal(q.isDisplayable(metric("A", { status: "unavailable" })), false);
assert.equal(q.isDisplayable(metric("A", { latest_value: null })), false);
for (const status of ["warn", "error", "info"]) {
  assert.equal(q.isDisplayable(metric("A", { status })), true, `${status} 有值可展示`);
  assert.equal(q.isVerifiedCurrent(metric("A", { status })), false, `${status} 不算已核验`);
}
assert.equal(q.isVerifiedCurrent(metric("A")), true);
assert.equal(q.metricChangeUnit(metric("A", { unit: "%" })), "百分点");
assert.equal(q.metricChangeUnit(metric("A", { unit: "B" })), null, "B 单位保持待确认，不推断十亿美元");
assert.equal(q.metricChangeUnit(metric("A", { unit: "weird" })), null);
assert.equal(q.changeNumber("+0.4%"), 0.4, "真实 XAUUSD adapter 的正百分比字符串可解析");
assert.equal(q.changeNumber("-0.4%"), -0.4, "真实 XAUUSD adapter 的负百分比字符串可解析");
assert.equal(q.changeNumber("0%"), 0, "零百分比字符串保持为零");
assert.equal(q.changeNumber("1,234.5"), 1234.5, "合法千分位数字字符串可解析");
assert.equal(q.changeNumber("not-a-number"), null, "无效文本不能退化为零");
assert.equal(q.changeDirection("not-a-number"), "missing");
assert.equal(q.changeDirection("0%"), "flat", "合法零变化不是缺失");
assert.equal(q.metricChangeUnit(metric("A", { unit: "USD/oz", one_week_change: "+0.4%" })), "%", "显式百分比变化保留百分比单位");
assert.equal(q.sampleWindow([metric("A"), metric("B", { latest_date: "2026-10-25" })]).sameDay, false);
assert.equal(q.sampleWindow([metric("A"), metric("B")]).text, "2026-10-19");
const invalidDateWindow = q.sampleWindow([
  metric("A", { latest_date: "2026-02-31" }),
  metric("B", { latest_date: "2026-03-01" }),
]);
assert.equal(invalidDateWindow.sameDay, false, "不存在的日期不能被判为同日");
assert.equal(invalidDateWindow.spanDays, null, "不存在的日期不能参与跨度计算");
assert.equal(invalidDateWindow.text, "时间待核验");
assert.equal(q.shortDate("2026-02-31"), "—", "不存在的日期不能进入短日期展示");
assert.equal(q.sampleWindow([metric("A", { latest_date: null })]).text, "时间未提供");
assert.equal(q.sampleWindow([metric("A", { latest_date: "2026-02-28" }), metric("B", { latest_date: "2026-03-01" })]).spanDays, 1);

// --- heatmap
const all = [
  metric("US10Y", { one_week_change: -0.09, latest_value: 5.15 }),
  metric("TGA", { unit: "B", one_week_change: 75.966, latest_value: 948.492 }),
  metric("VIX", { unit: "index", one_week_change: 3.23, latest_value: 18.44 }),
  metric("XAUUSD", { unit: "USD/oz", one_week_change: null, latest_value: 3993.67 }),
  metric("GLD_HOLDINGS", { status: "info" }),
  metric("FED_BS", { status: "warn", unit: "B", one_week_change: 8.079, latest_value: 6755.6 }),
];
const heat = renderToStaticMarkup(React.createElement(Heatmap, { metrics: all }));
assert.doesNotMatch(heat, /&lt;-1%|-1~0%|0~1%|&gt;1%/, "不得保留统一百分比图例");
assert.doesNotMatch(heat, /VIX_FULL|波动率恐慌指数/, "VIX 只占一格");
assert.equal((heat.match(/data-heatmap-cell="VIX"/g) ?? []).length, 1);
assert.match(heat, /不可横向比较幅度/);
assert.match(heat, /-0\.09 百分点/, "利率变化带单位");
assert.match(heat, /\+3\.23 点/);
assert.match(heat, /data-heatmap-cell="XAUUSD" data-heatmap-kind="no-change"/);
assert.match(heat, /周变化 —/, "null 周变化显示 —，仍显示最新值");
assert.match(heat, /3,993\.67|3993\.67/);
assert.match(heat, /data-heatmap-cell="TGA" data-heatmap-kind="unit-unknown"/);
assert.match(heat, /单位待核验/);
assert.match(heat, /data-heatmap-cell="FED_BS" data-heatmap-kind="unverified"/);
assert.match(heat, /近期值/);
assert.match(heat, /data-heatmap-cell="DXY" data-heatmap-kind="missing"/);
assert.equal(HEATMAP_GROUPS.flatMap(g => g.cells).filter(c => c.key.startsWith("VIX")).length, 1);

// --- KPI count
const kpiPrimary = renderToStaticMarkup(React.createElement(MarketPriceCards, { metrics: all, only: "primary" }));
assert.equal((kpiPrimary.match(/class="market-monitor-price-card"/g) ?? []).length, 4, "总览首屏最多 4 张 KPI");
const kpiSecondary = renderToStaticMarkup(React.createElement(MarketPriceCards, { metrics: all, only: "secondary" }));
assert.equal((kpiSecondary.match(/class="market-monitor-price-card"/g) ?? []).length, 6);

// --- overview verdict
const key4 = (date, over = {}) => ["XAUUSD", "DXY", "REAL_10Y", "US10Y"].map(k => metric(k, { latest_date: date, ...over }));
const ov = (metrics) => renderToStaticMarkup(React.createElement(OverviewVerdict, { metrics, statusLabel: "x", context: "ctx" }));
assert.match(ov(key4("2026-10-19")), /4 项关键指标同日观测/);
const mixed = key4("2026-10-19"); mixed[0] = metric("XAUUSD", { latest_date: "2026-10-25" });
assert.match(ov(mixed), /观测日不一致[\s\S]*尚未核验/);
assert.match(ov(key4("2026-02-31")), /关键指标时间待核验/);
assert.match(ov(key4("2026-10-19", { status: "warn" })), /待核验/);
assert.doesNotMatch(ov(mixed), /应涨|应跌|胜率|建议入场/);

// --- pricing-chain verdict
const pc = (metrics) => renderToStaticMarkup(React.createElement(PricingChainVerdict, { metrics }));
assert.match(pc([metric("REAL_10Y"), metric("DXY")]), /待验证：缺少/);
assert.match(pc(mixed), /观测日不同/);
assert.match(pc(key4("2026-02-31")), /各指标时间待核验/);
const sameDay = [metric("REAL_10Y", { one_week_change: 0.1 }), metric("DXY", { unit: "index", one_week_change: -1 }), metric("T10YIE"), metric("XAUUSD", { unit: "USD/oz", one_week_change: 20 })];
assert.match(pc(sameDay), /实际比较区间未提供/);
assert.doesNotMatch(pc(sameDay), /存在背离：|同窗观测下|未出现与常见反向关系相悖/);
for (const values of [
  sameDay.map((item, index) => ({ ...item, change_window: index ? "weekly" : "daily" })),
  sameDay.map((item) => ({ ...item, one_week_change: 0 })),
  sameDay.map((item) => ({ ...item, unit: "unknown" })),
]) {
  assert.match(pc(values), /实际比较区间未提供/);
  assert.doesNotMatch(pc(values), /存在背离：|同窗观测下|未出现与常见反向关系相悖/);
}
const xauPercentChange = [metric("REAL_10Y", { one_week_change: -0.1 }), metric("DXY", { unit: "index", one_week_change: -1 }), metric("T10YIE"), metric("XAUUSD", { unit: "USD/oz", one_week_change: "+0.4%" })];
assert.match(pc(xauPercentChange), /▲ 1W \+0\.4 %/);
assert.doesNotMatch(pc(xauPercentChange), /黄金周变化未提供/);
assert.match(pc([...sameDay.slice(0, 3), metric("XAUUSD", { unit: "USD/oz", one_week_change: null })]), /黄金周变化未提供/);
assert.match(pc([metric("REAL_10Y", { one_week_change: null }), metric("DXY", { one_week_change: null }), metric("T10YIE", { one_week_change: null }), metric("XAUUSD", { unit: "USD/oz", one_week_change: 20 })]), /周变化未提供：10年实际利率、美元指数/);
assert.doesNotMatch(pc([metric("REAL_10Y", { one_week_change: null }), metric("DXY", { one_week_change: null }), metric("T10YIE", { one_week_change: null }), metric("XAUUSD", { unit: "USD/oz", one_week_change: 20 })]), /未出现与常见反向关系相悖/);
assert.match(pc(sameDay), /改判条件/);

// --- cross asset verdict
const ca = renderToStaticMarkup(React.createElement(CrossAssetVerdict, { metrics: all }));
assert.match(ca, /需复核[\s\S]*GLD_HOLDINGS|需复核/);
assert.match(ca, /窗口未核验·分项变化/);
assert.doesNotMatch(ca, /同窗口·已核验变化方向|未出现相互矛盾|不等于统计相关或因果/);
const caEmpty = renderToStaticMarkup(React.createElement(CrossAssetVerdict, { metrics: [] }));
assert.match(caEmpty, /没有足够的已核验变化数据/);
assert.doesNotMatch(caEmpty, /未出现相互矛盾/);
const crossAssetKeys = HEATMAP_GROUPS.flatMap((group) => group.cells.map((cell) => cell.key));
const completeCrossAsset = crossAssetKeys.map((key) => metric(key, {
  latest_date: "2026-10-19",
  latest_value: 1,
  unit: key === "XAUUSD" ? "USD/oz" : key === "DXY" || key === "VIX" ? "index" : "%",
  one_week_change: 0,
}));
const caCompleteZero = renderToStaticMarkup(React.createElement(CrossAssetVerdict, { metrics: completeCrossAsset }));
assert.match(caCompleteZero, /已核验变化均为零/);
assert.doesNotMatch(caCompleteZero, /同窗口·已核验变化方向|未出现相互矛盾/, "合法零值不能单独形成同窗方向结论");

const completeCrossAssetDirectional = completeCrossAsset.map((item, index) => index === 0 ? { ...item, one_week_change: 0.1 } : item);
const caCompleteDirectional = renderToStaticMarkup(React.createElement(CrossAssetVerdict, { metrics: completeCrossAssetDirectional }));
assert.match(caCompleteDirectional, /实际比较区间未提供/);
assert.doesNotMatch(caCompleteDirectional, /同窗口·已核验变化方向|未出现相互矛盾/);

const caDifferentDate = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional.map((item, index) => index === 0 ? { ...item, latest_date: "2026-10-20" } : item),
}));
assert.match(caDifferentDate, /观测日期未对齐/);
assert.doesNotMatch(caDifferentDate, /同窗口·已核验变化方向|未出现相互矛盾/);

const caUnknownPeriod = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional.map((item) => ({ ...item, change_window: "foo" })),
}));
assert.match(caUnknownPeriod, /实际比较区间未提供/);
assert.doesNotMatch(caUnknownPeriod, /同窗口·已核验变化方向|未出现相互矛盾/);

const caPseudoWeeklyDaily = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional.map((item, index) => ({ ...item, change_window: index === 0 ? "weekly" : "daily" })),
}));
assert.match(caPseudoWeeklyDaily, /实际比较区间未提供/);
assert.doesNotMatch(caPseudoWeeklyDaily, /同窗口·已核验变化方向|未出现相互矛盾/);

const caMissingPeriod = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional,
}));
assert.match(caMissingPeriod, /实际比较区间未提供/);
assert.doesNotMatch(caMissingPeriod, /同窗口·已核验变化方向|未出现相互矛盾/);

const caMissingValue = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional.map((item, index) => index === 0 ? { ...item, latest_value: null } : item),
}));
assert.match(caMissingValue, /缺失或未通过核验的变化字段/);
assert.doesNotMatch(caMissingValue, /同窗口·已核验变化方向|未出现相互矛盾/);

const caUnknownUnit = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional.map((item, index) => index === 0 ? { ...item, unit: "B" } : item),
}));
assert.match(caUnknownUnit, /单位待核验/);
assert.doesNotMatch(caUnknownUnit, /同窗口·已核验变化方向|未出现相互矛盾/);

const caInvalidDate = renderToStaticMarkup(React.createElement(CrossAssetVerdict, {
  metrics: completeCrossAssetDirectional.map((item, index) => index === 0 ? { ...item, latest_date: "2026-02-31" } : item),
}));
assert.match(caInvalidDate, /时间待核验[\s\S]*暂不形成跨资产方向结论/);
assert.doesNotMatch(caInvalidDate, /未出现相互矛盾/);

// --- calendar
assert.equal(calendarSurprise({ actual: "3.1%", consensus: "3.0%" }), "+0.1 个百分点");
assert.equal(calendarSurprise({ actual: null, consensus: "3.0%" }), null, "缺 actual 不计算");
assert.equal(calendarSurprise({ actual: "3.1%", consensus: "20K" }), null, "单位不同不计算");
assert.equal(calendarSurprise({ actual: "150K", consensus: "140K" }), "+10K", "非百分比单位保持原单位");
const ev = (over) => ({ title: "t", pub_time: "2026-10-22T12:30:00Z", star: 3, actual: null, consensus: "2.8", previous: "2.7", affect_txt: "", release_state: "upcoming", is_high_impact: false, event_date: "2026-10-22", ...over });
const cal = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [
  ev({ title: "CPI", is_high_impact: true }),
  ev({ title: "NFP", release_state: "released", actual: "150K", consensus: "140K", pub_time: "2026-10-18T12:30:00Z" }),
] }));
assert.match(cal, /CPI/);
assert.match(cal, /NFP/);
assert.match(cal, /\+10K/);
const calEmpty = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [ev({ release_state: "released" })] }));
assert.match(calEmpty, /预期差待公布，不计算/);

console.log("Market monitor readability: quality gates, unit-aware heatmap, 4 KPI, verdicts and calendar surprise checks passed.");

const { HistoryObservationPanel } = load("@/components/market-monitor/HistoryObservationPanel");
const qualifiedHistory = {
  series: [{ date: "2026-10-19", REAL_10Y: 2.5 }, { date: "2026-10-21", REAL_10Y: 2.6 }],
  source_timeframe: "1d", series_metadata: { REAL_10Y: {
    observed_points: 3, valid_points: 2, line_eligible: false, expected_calendar_known: false,
  } },
};
const qualifiedHistoryHtml = renderToStaticMarkup(React.createElement(HistoryObservationPanel, {
  history: qualifiedHistory, metrics: [], timeframe: "1W", seriesKeys: ["REAL_10Y"],
}));
assert.match(qualifiedHistoryHtml, /原始观测 3 个；合格观测 2 个/);
assert.match(qualifiedHistoryHtml, /覆盖率未知/);
assert.doesNotMatch(qualifiedHistoryHtml, /<polyline/, "没有日历资格时不能连接历史点");
assert.equal((qualifiedHistoryHtml.match(/<circle/g) ?? []).length, 2);

// DB-only day precision: exercise the actual adapter, sorting and SSR consumers.
const { calendarDate, calendarEventTime, formatCalendarEventTime, compareCalendarEventTime } = load("@/lib/calendarEventTime");
const { sortDashboardCalendarEvents } = load("@/components/dashboard/DashboardRightPanelModel");
const { MarketMonitorCalendarSection, CalendarEventCard } = load("@/components/market-monitor/MarketMonitorTabSections");
const dayEvent = ev({ title: "日期型未来事件", pub_time: null, event_date: "2099-12-03", start_date: null,
  time_precision: "day", time_status: "unavailable", timezone: null, star: 4,
  source_refs: [{ source: "fixture-calendar", source_ref: "fixture:day" }], quality: { status: "partial" } });
const pastPending = { ...dayEvent, title: "过去仍待确认", event_date: "2000-01-01", release_state: "pending" };
const clockEvent = ev({ title: "明确时刻", pub_time: "2099-12-02T18:30:00Z", event_date: "2099-12-02", star: 4 });
const unknownEvent = { ...dayEvent, title: "无日期", event_date: null };
const invalidEvent = { ...dayEvent, event_date: "2099-02-29", start_date: "2099-04-31" };
assert.equal(calendarDate("2000-02-29"), "2000-02-29");
for (const value of ["2100-02-29", "2026-02-31", "2026-13-01", "2026-00-01", "0000-01-01", "2026-1-01", "2026-11-03T00:00:00Z", null]) {
  assert.equal(calendarDate(value), null);
}
assert.equal(formatCalendarEventTime(dayEvent), "2099-12-03 时间未公布/未提供");
assert.equal(formatCalendarEventTime(clockEvent), "2099-12-03 02:30（北京时间）");
assert.equal(calendarEventTime(dayEvent).timestamp, null);
assert.equal(calendarEventTime(invalidEvent).date, null);
assert.equal(calendarEventTime({ ...invalidEvent, start_date: "2099-12-04" }).date, "2099-12-04");
for (const pub_time of [null, "", "invalid", "2099-02-31T12:00:00Z", "2099-12-03", "2099-12-03T12:00:00"]) {
  assert.equal(calendarEventTime({ ...clockEvent, pub_time }).timestamp, null);
}
assert.equal(calendarEventTime({ ...dayEvent, pub_time: clockEvent.pub_time }).timestamp, null, "day 优先于旧占位时刻");
assert.equal(calendarEventTime({ ...clockEvent, time_status: "unavailable" }).timestamp, null);
for (const descending of [false, true]) {
  const sorted = [unknownEvent, dayEvent, clockEvent].sort((a, b) => compareCalendarEventTime(a, b, descending));
  assert.deepEqual(sorted.map(e => e.title), [clockEvent.title, dayEvent.title, unknownEvent.title]);
}
const snapshot = JSON.stringify([dayEvent, pastPending, clockEvent, unknownEvent]);
const railHtml = (events, freshness = null) => renderToStaticMarkup(React.createElement(MarketEvidenceRail, {
  metrics: [], history: null, sourceTrace: [], events, generatedAt: null, status: "partial", freshness,
  isLoading: false, isError: false,
}));
const dateRail = railHtml([unknownEvent, dayEvent, clockEvent, pastPending]);
assert.match(dateRail, /明确时刻[\s\S]*2099-12-03 02:30（北京时间）/);
assert.doesNotMatch(dateRail, /过去仍待确认|1970|Invalid Date|00:00/);
assert.match(railHtml([dayEvent]), /日期型未来事件[\s\S]*2099-12-03 时间未公布\/未提供/);
assert.match(railHtml([invalidEvent]), /日期未提供 时间未公布\/未提供/);
assert.match(railHtml([unknownEvent]), /日期未提供 时间未公布\/未提供/);
assert.match(railHtml([dayEvent], { is_stale: true }), /日历已过期 · 仅供参考/);
assert.match(railHtml([pastPending]), /暂无待公布事件/, "过去 pending 不得推断为 upcoming 或 released");
assert.deepEqual(Array.from(sortDashboardCalendarEvents([unknownEvent, dayEvent, clockEvent, pastPending], "2099-12-01"), e => e.title),
  [clockEvent.title, dayEvent.title, pastPending.title, unknownEvent.title]);
class BeijingBoundaryDate extends Date {
  constructor(...args) { super(...(args.length ? args : ["2099-12-02T18:30:00Z"])); }
}
const boundaryModel = loader({}, { Date: BeijingBoundaryDate })("@/components/dashboard/DashboardRightPanelModel");
const yesterdayBeijing = { ...dayEvent, title: "北京时间昨日", event_date: "2099-12-02" };
const nextWeekBeijing = { ...dayEvent, title: "北京时间未来七日", event_date: "2099-12-10" };
assert.equal(boundaryModel.sortDashboardCalendarEvents([yesterdayBeijing, nextWeekBeijing])[0].title,
  nextWeekBeijing.title, "Dashboard 日期窗口应按北京时间计算");
const dateHighlights = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [unknownEvent, dayEvent, pastPending] }));
assert.match(dateHighlights, /日期型未来事件[\s\S]*2099-12-03 时间未公布/);
assert.doesNotMatch(dateHighlights, /过去仍待确认|1970|00:00/);
for (const star of [null, undefined, -1, 1.5, 6, NaN, Infinity, "4", true]) {
  const event = { ...dayEvent, star, is_high_impact: null };
  const highlights = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [event] }));
  const card = renderToStaticMarkup(React.createElement(CalendarEventCard, { event }));
  for (const html of [highlights, card]) {
    assert.match(html, /重要性未提供/);
    assert.doesNotMatch(html, /低|★|高影响/);
  }
}
for (const [star, label] of [[0, "低"], [3, "★★★"]]) {
  const event = { ...dayEvent, star, is_high_impact: false };
  for (const html of [
    renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [event] })),
    renderToStaticMarkup(React.createElement(CalendarEventCard, { event })),
  ]) assert.ok(html.includes(label));
}
const highWithoutStar = { ...dayEvent, star: null, is_high_impact: true };
const highHighlights = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [highWithoutStar] }));
const highCard = renderToStaticMarkup(React.createElement(CalendarEventCard, { event: highWithoutStar }));
assert.match(highHighlights, /重要性未提供 · 高影响/);
assert.match(highCard, /重要性未提供[\s\S]*>高<\/span>/);
assert.doesNotMatch(highHighlights + highCard, /低|★/);
const sectionHtml = (events) => renderToStaticMarkup(React.createElement(MarketMonitorCalendarSection, {
  sourceLabel: "fixture-calendar", latestDate: "2099-12-01", generatedAt: null, events,
  calendarStatus: "partial", calendarStats: null, calendarFreshness: { is_stale: true, reason: "fixture-stale", cache_age_seconds: 600 },
  eventsIsLoading: false, eventsIsError: false, sourceTrace: [], marketRegimes: [],
}));
for (const event of [dayEvent, pastPending, clockEvent, invalidEvent, unknownEvent]) {
  const html = sectionHtml([event]);
  assert.ok(html.includes(formatCalendarEventTime(event)));
  assert.doesNotMatch(html, /1970|Invalid Date|00:00/);
  if (event === pastPending) assert.match(html, /结果待确认/);
}
const later = { ...dayEvent, title: "更晚日历", event_date: "2099-12-04" };
const highlightOrder = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [later, unknownEvent, dayEvent] }));
assert.match(highlightOrder, /日期型未来事件/);
assert.doesNotMatch(highlightOrder, /更晚日历|无日期/);
const releasedOrder = renderToStaticMarkup(React.createElement(CalendarHighlights, { events: [dayEvent, later, unknownEvent].map(e => ({ ...e, release_state: "released", actual: "1" })) }));
assert.match(releasedOrder, /更晚日历/);
assert.doesNotMatch(releasedOrder, /日期型未来事件|无日期/);
assert.equal(JSON.stringify([dayEvent, pastPending, clockEvent, unknownEvent]), snapshot, "展示排序不得修改状态、来源或质量");
const response = { events: [dayEvent, pastPending], status: "partial", freshness: { is_stale: true, reason: "fixture-stale", cache_age_seconds: 600 } };
const calendarHook = hookRunner("@/hooks/useJin10Calendar", "useJin10Calendar", {
  "@/adapters/apiClient": { async fetchJson(path) { assert.equal(path, "/api/events/calendar-summary"); return response; } },
}, {}, new QueryClient());
calendarHook.render(); calendarHook.flush(); await tick();
const calendarState = calendarHook.flush();
assert.equal(calendarState.data, response.events);
assert.equal(calendarState.freshness, response.freshness);
assert.equal(calendarState.status, "partial");
assert.equal(calendarState.data[1].release_state, "pending");
calendarHook.unmount();
console.log("Calendar day precision: strict dates, Beijing clocks, unknown-last ordering, SSR and unchanged source/status/freshness passed.");


// A fresh transport may omit comparisons even though the old TS interface marks it required.
// Render the real component: absent history must not erase independently available probabilities.
const { FedWatchContent } = load("@/components/market-monitor/FedWatchPanel");
const fedMeeting = { meeting_date: "2099-12-17", expected_rate_pct: 3.125, expected_change_bp: -12.5,
  prob_below_current_target: 0.2, prob_at_current_target: 0.8, prob_above_current_target: 0,
  bins: [{ target_low: 3, target_high: 3.25, probability: 0.8 }] };
const fedData = { snapshot_id: "offline-fedwatch", as_of: "2099-12-01T00:00:00Z", source_health: { status: "fresh" },
  next_meeting: fedMeeting, year_end: null, repricing: { direction: null, strength: null },
  factor: { market_implied_path: { meetings: [fedMeeting] } } };
const fedHtml = (data = fedData, overrides = {}) => renderToStaticMarkup(React.createElement(FedWatchContent, {
  state: { data, loading: false, error: false, ...overrides },
}));
for (const comparisons of [undefined, null, {}, { "1w": { expected_rate_delta_bp: 0 } }]) {
  const meeting = { ...fedMeeting, comparisons };
  const html = fedHtml({ ...fedData, factor: { market_implied_path: { meetings: [meeting] } } });
  assert.match(html, /2099-12-17[\s\S]*20.0% \/ 80.0% \/ 0.0%/);
  assert.match(html, /3.125/);
  assert.match(html, /历史比较未提供时显示 —（未知）/);
  const row = html.match(/<tbody><tr[^>]*>([\s\S]*?)<\/tr>/)[1];
  const cells = [...row.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map(match => match[1]);
  assert.deepEqual(cells.slice(-3), comparisons?.["1w"] ? ["—", "0.00", "—"] : ["—", "—", "—"], "unknown is distinct from an actual zero comparison");
}
for (const partial of [{}, { factor: null }, { source_health: { status: "fresh" }, factor: { market_implied_path: { meetings: [{ ...fedMeeting, bins: undefined }] } } }]) {
  assert.doesNotThrow(() => fedHtml(partial));
}
assert.match(fedHtml(null, { error: true }), /FedWatch 读取失败/);
assert.doesNotMatch(fedHtml(null, { error: true }), /沿用上次快照/);
assert.match(fedHtml(fedData, { error: true }), /刷新失败 · 沿用上次快照/);
assert.match(fedHtml({ ...fedData, source_health: { status: "stale" } }), /过期 · 仅供历史参考/);
console.log("FedWatch partial-data rendering PASS: missing/null/partial comparisons, real zero, missing bins/factor, empty/error/stale states.");

// Keep the real page, legacy navigation and partial-data regression in the normal frontend gate.
await import("./check-market-prototype.mjs");
