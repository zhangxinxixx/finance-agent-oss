import assert from "node:assert/strict";
import { loader, React, renderToStaticMarkup, hookRunner, tick } from "./strategy-test-harness.mjs";

// Exercise the production page and components offline, including old deep links.
// Network access is forbidden by the shared harness; fixtures live only in this script.
let location = { pathname: "/market-monitor", search: "", hash: "" };
let mainState = { data: null, history: null, historyTimeframe: "1M", setHistoryTimeframe() {},
  isLoading: false, isRefreshing: false, isError: true, error: new Error("monitor 503"),
  historyError: new Error("legacy history 503"), refetch() {} };
let crossState = { window: "30D", history: null, calendar: null, historyLoading: false, calendarLoading: false,
  historyError: "history 503", calendarError: "calendar 503", setWindow() {}, refetch() {} };
const fedMeeting = { meeting_date: "2099-12-17", expected_rate_pct: 3.125, expected_change_bp: -12.5,
  cut_probability: 0.2, hold_probability: 0.8, hike_probability: 0, bins: [] };
const fedState = { loading: false, error: false, data: { source_health: { status: "fresh" },
  as_of: "2099-12-01T00:00:00Z", factor: { market_implied_path: { meetings: [fedMeeting] } } } };
const router = { Link: ({ to, children, replace, ...props }) => React.createElement("a", { ...props, href: to }, children),
  useLocation: () => location, useNavigate: () => () => {} };
const studyState = { reading: { isPending: true }, status: { isPending: true }, report: { isPending: true } };
const load = loader({
  "react-router-dom": router,
  "@/hooks/useGoldOrderflowStudy": { useGoldOrderflowStudy: () => studyState },
  "@/hooks/useMarketMonitor": { useMarketMonitor: () => mainState, useCrossAssetMonitor: () => crossState },
  "@/hooks/useFedWatch": { useFedWatch: () => fedState },
  "@/hooks/useJin10Calendar": { useJin10Calendar: () => ({ data: [], generatedAt: null, status: "unavailable", stats: null, freshness: null, isLoading: false, isError: true }) },
  "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } },
});
const { resolveMarketSection, MARKET_SECTIONS } = load("@/components/market-monitor/MarketSectionNav");
const { MarketMonitorPage } = load("@/pages/MarketMonitorPage");
const { resolveNavGroup, getSubNavSections } = load("@/app/navigation");
const { QueryClient, QueryClientProvider } = load('@tanstack/react-query');
const client = new QueryClient();
const page = () => renderToStaticMarkup(React.createElement(QueryClientProvider, { client }, React.createElement(MarketMonitorPage)));
assert.deepEqual(Array.from(MARKET_SECTIONS, item => item.label), ["跨资产", "因子分析", "定价链", "市场总览", "事件日历", "政策预期", "市场赔率", "资金持仓", "结构性需求", "黄金订单流"]);
assert.equal(resolveNavGroup("/market-monitor", "?tab=odds", "#market-odds"), "market");
const intelSubItems = getSubNavSections("intel-risk").flatMap(section => section.items);
assert.equal(intelSubItems.some(item => item.id === "intel-odds" || item.label === "热点赔率"), false);
assert.equal(resolveMarketSection(), "market-cross-asset");
assert.equal(resolveMarketSection("#unknown", "?tab=pricing-chain"), "market-pricing-chain");
assert.equal(resolveMarketSection("#market-cross-asset", "?tab=odds"), "market-cross-asset");
assert.equal(resolveMarketSection("#market-fedwatch"), "market-policy");
let html = page();
assert.match(html, /行情与预期[\s\S]*cross-asset-workspace[\s\S]*cross-asset-panel[\s\S]*cross-asset-drivers[\s\S]*全部市场观测与来源/);
assert.match(html, /关键变化[\s\S]*历史对照[\s\S]*日变动[\s\S]*周变动[\s\S]*月变动/);
assert.doesNotMatch(html, /历史窗口不可用|history 503|calendar 503/, "history must not dominate current observations");
assert.match(html, /href="\/market-monitor\?chart=candlestick#market-cross-asset"[^>]*>黄金日 K/);
assert.match(html, /href="\/rates-dollar\?section=curve"/);
assert.doesNotMatch(html, /历史窗口读取失败/, "legacy history error must not describe the independent cross-asset window");
location.search = "?chart=history";
const historyPage = page();
assert.match(historyPage, /历史窗口不可用[\s\S]*history 503/);
assert.match(historyPage, /跨资产图框，暂无可绘制窗口/);
assert.match(historyPage, /calendar 503/);
assert.equal((historyPage.match(/刷新行情/g) ?? []).length, 1);
location.search = "";
assert.match(html, /行情与定价[\s\S]*政策与赔率[\s\S]*资金与需求[\s\S]*黄金订单流/);
assert.doesNotMatch(html, /更多行情视图|最强反证 · 未提供|查看各资产变化热图|跨资产周／月变化对照表/);
assert.equal((html.match(/class="cross-asset-quotes"/g) ?? []).length, 1, "single quote strip");
assert.equal((html.match(/刷新行情/g) ?? []).length, 1, "one refresh covers the selected view");
assert.doesNotMatch(html, /id="market-overview"|id="market-pricing-chain"|id="market-calendar"|NaN|Infinity/);
assert.equal((html.match(/<section id="market-(?:overview|pricing-chain|cross-asset|factors|calendar|odds|policy|funds|structure)"/g) ?? []).length, 1, "render only the selected workspace");

for (const [tab, id] of [["overview", "overview"], ["pricing-chain", "pricing-chain"], ["cross-asset", "cross-asset"], ["factors", "factors"], ["calendar", "calendar"], ["odds", "odds"], ["policy", "policy"], ["funds", "funds"], ["structure", "structure"]]) {
  for (const deepLink of [{ search: `?tab=${tab}&tag=a&tag=b`, hash: "" }, { search: "?tag=a&tag=b", hash: `#market-${id}` }]) {
    location = { ...location, ...deepLink };
    html = page();
    assert.ok(html.includes(`id="market-${id}"`), `${tab} reaches actual content`);
    assert.equal((html.match(/<section id="market-(?:overview|pricing-chain|cross-asset|factors|calendar|odds|policy|funds|structure)"/g) ?? []).length, 1);
    assert.match(html, /href="\/market-monitor\?tag=a&amp;tag=b#market-cross-asset"/, "workspace switches strip tab query and preserve unrelated parameters");
  }
}
location = { ...location, hash: "#market-fedwatch", search: "" };
html = page();
assert.match(html, /id="market-fedwatch"[\s\S]*2099-12-17[\s\S]*20.0% \/ 80.0% \/ 0.0%/);
assert.match(html, /3.125/);
assert.match(html, /历史比较未提供时显示 —（未知）/);
location = { ...location, hash: "#market-overview", search: "" };
assert.match(page(), /历史窗口读取失败/, "legacy history failures remain visible in their own workspace");

// A failed monitor/history response must not hide independent driver metrics or FedWatch.
const metric = { key: "REAL_10Y", label: "10Y 实际利率", group: "rates", latest_date: "2099-12-01", latest_value: 2.375,
  unit: "%", one_week_change: null, one_month_change: null, status: "warn", interpretation: "", snapshot_id: "offline-metric" };
mainState = { ...mainState, data: { metrics: [metric], source: "api", source_trace: [] } };
location.hash = "#market-cross-asset";
html = page();
assert.match(html, /<td>2\.375%<\/td><td>—<\/td><td>—<\/td><td>—<\/td>[\s\S]*?title="2099-12-01">12-01 · 需关注/);
assert.doesNotMatch(html, /0 bp/, "missing weekly/monthly changes stay empty");
assert.match(html, /本次市场监控刷新失败/);
crossState = { ...crossState, historyError: null, calendarError: null, historyLoading: true };
location.search = "?chart=history";
assert.match(page(), /历史窗口加载中[\s\S]*正在读取历史窗口/);
location.search = "";
mainState = { ...mainState, data: null, isLoading: true };
assert.doesNotThrow(page);
location = { pathname: "/market-monitor", search: "?tab=orderflow", hash: "" };
assert.match(page(), /黄金订单流[\s\S]*正在核对最近五分钟/);
location = { ...location, search: "", hash: "#market-orderflow" };
studyState.reading = { isError: true, error: new Error("reading 503"), data: {
  start_utc: "2099-11-01T00:00:00Z", end_utc: "2099-12-01T00:00:00Z", window_end_utc: "2099-11-01T01:00:00Z",
  window_start_utc: "2099-11-01T00:55:00Z", state: "current", snapshot_id: "sample",
  headline: "永续出现买盘，现货成交分化", meaning: "跨市场方向尚未确认。", watch: "核对下一窗口的现货成交。",
  groups: [], markets: [{ market: "bitfinex_xaut_usd", name: "Bitfinex", minutes: 5, reason: null, trades: 2,
    buy: 0, sell: 1234.5, ofi: null, mid_change_bps: 0, absorption: null }],
  validation: { status: "no_reference", headline: "当前不能据此判断金价", detail: "缺少配对的参考收盘。", horizons: [] },
} };
html = page();
assert.match(html, /本次盘面解读读取失败。reading 503/);
assert.match(html, /上次读取的窗口[\s\S]*永续出现买盘，现货成交分化[\s\S]*核对下一窗口的现货成交/);
assert.match(html, /当前不能据此判断金价[\s\S]*<details[^>]*><summary>核对这五分钟的成交与盘口/);
assert.match(html, /1,234\.5<\/td><td>—<\/td><td>0<\/td>/);
assert.doesNotMatch(html, /<details[^>]*\sopen(?:=|\s|>)/);
assert.doesNotMatch(html, /aria-label="各市场采集状态"/);
const samplePoint = { mid: 3601, delta: 2, buy: 2, sell: 0, pressure: 1, trades: 1, obi: -.4, segment: "first", state: "buy" };
studyState.reading.data.history = {
  times: [60,120,180,240,300,360],
  venues: [{ market: "bitfinex_xaut_usd", name: "Bitfinex", symbol: "XAUT/USD", group: "spot", base: "XAUT", quote: "USD",
    points: [samplePoint, { ...samplePoint, state: "quiet", delta: 0, buy: 0, trades: 0, pressure: null },
      null, { ...samplePoint, segment: "second" }, { ...samplePoint, segment: "second", state: "balanced", delta: 0, buy: 1, sell: 1, trades: 2, pressure: 0 },
      { ...samplePoint, mid: 3602, segment: "second" }] }],
};
html = page();
assert.match(html, /价格与主动成交[\s\S]*中间价[\s\S]*五分钟买卖压力[\s\S]*交易所分时对照/);
assert.match(html, /五市场主动成交方向热图/);
assert.equal((html.match(/class="flow-cell is-[^"]+"/g) ?? []).length, 6);
assert.match(html, /class="flow-cell is-quiet"/);
assert.match(html, /class="flow-cell is-missing"/);
assert.match(html, /class="flow-cell is-flat"/);
assert.match(html, /role="group" aria-label="图表时间范围"|aria-label="图表时间范围"/);
assert.doesNotMatch(html, /NaN|Infinity/);

// Follow the actual hook's transport path; no normalization silently fills missing comparisons.
let failed = false;
const fedHook = hookRunner("@/hooks/useFedWatch", "useFedWatch", {
  "@/adapters/apiClient": { async fetchJson(url, init) {
    assert.equal(url, "/api/market/fedwatch/latest");
    assert.ok(init.signal);
    if (failed) throw new Error("503");
    return fedState.data;
  } },
}, {}, new QueryClient());
fedHook.render(0); fedHook.flush(); await tick();
const accepted = fedHook.flush();
assert.equal(accepted.data, fedState.data);
assert.equal(accepted.data.factor.market_implied_path.meetings[0].comparisons, undefined);
failed = true;
fedHook.render(1); fedHook.flush(); await tick();
const retained = fedHook.flush();
assert.equal(retained.error, true);
assert.equal(retained.data, fedState.data);
fedHook.unmount();
await import("./check-gold-orderflow-time-chart.mjs");
console.log("Market prototype wiring PASS: default 2:1 workspace, gold order-flow charts, all old/new deep links, single active section, preserved query, partial FedWatch and independent 503/loading states.");
