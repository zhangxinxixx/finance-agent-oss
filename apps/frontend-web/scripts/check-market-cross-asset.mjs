import assert from "node:assert/strict";
import { QueryClient } from "@tanstack/react-query";
import { hookRunner, tick } from "./strategy-test-harness.mjs";
import { createHash } from "node:crypto";
import { readFileSync, existsSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import vm from "node:vm";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const root = path.resolve(new URL("../src", import.meta.url).pathname);
function loader(mocks = {}) {
  const cache = new Map();
  function load(file) {
    if (cache.has(file)) return cache.get(file).exports;
    const module = { exports: {} };
    cache.set(file, module);
    const code = ts.transpileModule(readFileSync(file, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
    vm.runInNewContext(code, { module, exports: module.exports, Date, Intl, AbortController, require(name) {
      if (Object.hasOwn(mocks, name)) return mocks[name];
      if (!name.startsWith("@/") && !name.startsWith(".")) return require(name);
      const stem = name.startsWith("@/") ? path.join(root, name.slice(2)) : path.resolve(path.dirname(file), name);
      const target = [stem + ".ts", stem + ".tsx"].find(existsSync);
      if (!target) throw new Error(`Unknown dependency: ${name}`);
      return load(target);
    } }, { filename: file });
    return module.exports;
  }
  return name => load(path.join(root, name));
}
const calls = [];
const api = { ApiError: class extends Error {}, fetchJson: async (url, init) => { calls.push({ url, init }); return {}; } };
const load = loader({ "@/adapters/apiClient": api });
const adapter = load("adapters/marketMonitor.ts");
const model = load("components/market-monitor/crossAssetModel.ts");
const { CrossAssetChart } = load("components/market-monitor/CrossAssetChart.tsx");
const copy = value => JSON.parse(JSON.stringify(value));
const start = "2026-10-01";
const date = index => new Date(Date.parse(start) + index * 86_400_000).toISOString().slice(0, 10);
const version = (key, day) => createHash("sha256").update(`${key}/${day}`).digest("hex");
function fixture(window = "30D", count = 5) {
  const assets = { XAUUSD: [2000, "USD/oz"], DXY: [100, "index"], BRENT: [80, "USD/barrel"] };
  const raw = { generated_at: "2026-10-30T12:00:00Z", timeframe: window, resolution: "native", source_timeframe: "1d", window: { start_date: start, end_date: date(window === "30D" ? 29 : 89), as_of: window === "30D" ? "2026-10-30T12:00:00Z" : "2026-12-29T12:00:00Z", date_basis: "observation_date" }, series: [], series_metadata: {}, degraded: false };
  raw.series = Array.from({ length: count }, (_, i) => ({ date: date(i), ...Object.fromEntries(Object.entries(assets).map(([key, [base]]) => [key, base + i])) }));
  for (const [key, [, unit]] of Object.entries(assets)) raw.series_metadata[key] = { field: key, unit, source: `source-${key}`, valid_points: count, observed_points: count, native_frequency: "daily", actual_start: date(0), actual_end: date(count - 1), line_eligible: true, expected_calendar_known: true, calendar_status: "available", gap_reason: "", observations: raw.series.map(row => ({ date: row.date, value: row[key], qualified: true, quality_status: "ok", reason: null, unit, frequency: "daily", source: `source-${key}`, symbol: key, version_sha256: version(key, row.date), raw_ref: { version_sha256: version(key, row.date) } })) };
  return raw;
}
const normalized = adapter.normalizeMarketMonitorHistory(fixture());
assert.equal(normalized.series[0].BRENT, 80, "Brent normalization must retain original numeric values");
assert.equal(model.crossAssetWindowError(normalized, "30D"), null);
const series = model.CROSS_ASSETS.map(asset => model.buildCrossAssetSeries(normalized, asset.key));
assert.equal(series.length, 3);
for (const item of series) {
  assert.equal(item.points.length, 5);
  assert.equal(item.baseline.index, 100);
  assert.equal(item.segments.length, 1);
  assert.equal(item.lineEligible, true);
}
let changed = fixture();
changed.series[0].DXY = null;
changed.series_metadata.DXY.observations[0].qualified = false;
changed.series_metadata.DXY.actual_start = date(1);
let result = model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "DXY");
assert.equal(result.baseline.date, date(1));
assert.equal(result.baseline.raw, 101);
assert.equal(result.points[1].raw, 102);
assert.equal(result.points[1].index, 102 / 101 * 100, "different assets must keep different baseline dates and originals");
changed = fixture();
changed.series[2].XAUUSD = null;
changed.series_metadata.XAUUSD.observations[2].qualified = false;
result = model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "XAUUSD");
assert.equal(result.segments.length, 2, "null must split the plotted path, not be filtered before connection");
assert.equal(result.points.length, 4);
changed.series_metadata.XAUUSD.line_eligible = false;
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "XAUUSD").lineEligible, false);
changed.series_metadata.XAUUSD.line_eligible = true;
changed.series_metadata.XAUUSD.expected_calendar_known = false;
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "XAUUSD").lineEligible, false);
for (const mutate of [
  raw => { raw.series_metadata.BRENT.unit = "USD/oz"; },
  raw => { raw.series_metadata.BRENT.field = "DXY"; },
  raw => { raw.series_metadata.BRENT.observations[1].source = "other-provider"; },
  raw => { raw.series_metadata.BRENT.observations[1].symbol = "WTI"; },
  raw => { raw.series_metadata.BRENT.observations[1].version_sha256 = "wrong-version"; },
  raw => { raw.series_metadata.BRENT.observations[1].version_sha256 = null; },
  raw => { raw.series_metadata.BRENT.observations[1].raw_ref.version_sha256 = version("DXY", date(1)); },
  raw => { raw.series_metadata.BRENT.observations[1].qualified = false; },
  raw => { raw.series_metadata.BRENT.observations[1].value = 999; },
  raw => { raw.series_metadata.BRENT.observations[1].date = "2026-09-30"; },
  raw => { raw.series_metadata.BRENT.actual_start = date(1); },
]) {
  changed = fixture(); mutate(changed);
  assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 0, "wrong source, version, qualification, value, unit or window must fail closed");
  assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "DXY").points.length, 5, "a rejected asset must not erase another asset");
}
for (const badHash of ["bad", "", " ", "a".repeat(63), "a".repeat(65), "g".repeat(64), "a".repeat(64) + "\n", null, 123]) {
  for (const location of ["observation", "raw_ref", "both"]) {
    changed = fixture();
    const observation = changed.series_metadata.BRENT.observations[1];
    if (location !== "raw_ref") observation.version_sha256 = badHash;
    if (location !== "observation") observation.raw_ref.version_sha256 = badHash;
    assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 0,
      `invalid SHA-256 at ${location} must fail closed, including matching invalid hashes: ${JSON.stringify(badHash)}`);
  }
}
changed = fixture("30D", 30);
changed.series[10].BRENT = null;
changed.series_metadata.BRENT.observations[10].qualified = false;
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 29);
for (const observation of changed.series_metadata.BRENT.observations) {
  observation.version_sha256 = "bad";
  observation.raw_ref.version_sha256 = "bad";
}
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 0,
  "matching bad versions cannot authorize the previously accepted 29 points");
changed = fixture();
for (const observation of changed.series_metadata.BRENT.observations) {
  observation.version_sha256 = observation.version_sha256.toUpperCase();
  observation.raw_ref.version_sha256 = observation.version_sha256;
}
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 5, "full uppercase hex is valid");
for (const ref of [undefined, null, {}]) {
  changed = fixture();
  changed.series_metadata.BRENT.observations[1].raw_ref = ref;
  assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 5, "an absent optional ref version does not invalidate a full observation hash");
}
changed = fixture(); changed.series_metadata.BRENT.observations[1].raw_ref.version_sha256 = undefined;
assert.equal(model.buildCrossAssetSeries(changed, "BRENT").points.length, 0, "a present invalid ref version must not be treated as absent");
for (const mutate of [
  raw => { raw.timeframe = "1M"; },
  raw => { raw.window.end_date = date(30); },
  raw => { raw.window.as_of = "2026-09-30T12:00:00Z"; },
  raw => { raw.window.date_basis = "retrieved_at"; },
  raw => { raw.series.push(copy(raw.series[0])); },
  raw => { raw.series[0].date = "2026-09-30"; },
  raw => { raw.series[0].date = "2026-02-30"; },
  raw => { delete raw.series[0].date; },
]) {
  changed = fixture(); mutate(changed);
  assert.ok(model.crossAssetWindowError(adapter.normalizeMarketMonitorHistory(changed), "30D"));
}
assert.equal(model.crossAssetWindowError(adapter.normalizeMarketMonitorHistory(fixture("90D")), "90D"), null);
assert.ok(model.crossAssetWindowError(normalized, "90D"), "old 30-day data cannot appear under 90 days");
changed = fixture(); delete changed.series_metadata.BRENT;
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").baseline, null);
changed = fixture(); changed.series = []; for (const item of Object.values(changed.series_metadata)) item.observations = [];
assert.equal(model.buildCrossAssetSeries(adapter.normalizeMarketMonitorHistory(changed), "BRENT").points.length, 0);
const rawEvent = (id, day, extra = {}) => ({ event_id: id, title: `事件${id}`, event_date: day, start_date: null, pub_time: null, timezone: null, time_precision: "day", source_refs: [{ source: "official", source_ref: `calendar/${id}` }], release_state: "pending", ...extra });
const invalidClocks = [
  "2026-11-03T24:00:00Z", "2026-11-03T24:00:00.000Z", "2026-11-03T25:00:00Z",
  "2026-11-03T12:60:00Z", "2026-11-03T12:00:60Z", "2026-11-03T99:99:99Z",
  "2026-02-29T12:00:00Z", "2026-02-30T12:00:00Z", "2026-04-31T12:00:00Z",
  "2026-13-03T12:00:00Z", "2026-11-00T12:00:00Z",
  "2026-11-03T12:00:00+24:00", "2026-11-03T12:00:00-24:00",
  "2026-11-03T12:00:00+08:60", "2026-11-03T12:00:00-00:60",
  "2026-11-03T12:00:00+0800", "2026-11-03T12:00:00+8:00", "2026-11-03T12:00:00",
  "2026-11-03", "2026-11-03T12:00:00.Z", "2026-11-03T12:00:00Z\n",
];
for (const pub_time of invalidClocks) {
  assert.equal(model.crossAssetBeijingTime(pub_time), "时间未提供", `invalid clock must not display: ${pub_time}`);
  changed = fixture(); changed.window.as_of = pub_time;
  assert.ok(model.crossAssetWindowError(adapter.normalizeMarketMonitorHistory(changed), "30D"), `invalid as_of must fail the window gate: ${pub_time}`);
  const invalidCalendar = adapter.normalizeCrossAssetCalendar({ status: "available", events: [
    rawEvent("fallback", start, { pub_time, timezone: "UTC", time_precision: "datetime" }),
    rawEvent("no-day", null, { pub_time, timezone: "UTC", time_precision: "datetime" }),
  ] });
  const located = model.locateCrossAssetEvents(invalidCalendar, start, date(29));
  assert.equal(located.markers.length, 1);
  assert.equal(located.excluded, 1, "invalid clocks without an independent event day must be excluded");
  assert.equal(located.markers[0].date, start, "invalid clocks cannot move an independent event day");
  assert.equal(located.markers[0].timeLabel, "仅事件日，时刻／时区未提供");
}
for (const instant of ["2026-10-01T01:30:00+08:00", "2026-09-30T17:30:00Z", "2026-09-30T13:30:00-04:00", "2026-09-30T23:00:00+05:30"]) {
  const located = model.locateCrossAssetEvents(adapter.normalizeCrossAssetCalendar({ status: "available", events: [
    rawEvent("offset", "2026-09-30", { pub_time: instant, timezone: "source-offset", time_precision: "datetime" }),
  ] }), start, date(29));
  assert.equal(located.markers[0].date, start, "equivalent offset instants must share a Beijing day");
  assert.ok(located.markers[0].timeLabel.includes("01:30"));
  changed = fixture(); changed.window.as_of = instant.replace("2026-09-30", "2026-10-30").replace("2026-10-01", "2026-10-31");
  assert.equal(model.crossAssetWindowError(adapter.normalizeMarketMonitorHistory(changed), "30D"), null);
}
assert.ok(model.crossAssetBeijingTime("2024-02-29T23:59:59.123Z").includes("2024/03/01"), "real leap day and fractional seconds remain valid");
const calendar = adapter.normalizeCrossAssetCalendar({ status: "available", events: [
  rawEvent("start", start), rawEvent("end", date(29)), rawEvent("before", "2026-09-30"), rawEvent("after", date(30)),
  rawEvent("no-source", date(1), { source_refs: [{}] }), rawEvent("bad-date", "2026-02-30"),
  rawEvent("start-date", null, { start_date: date(2) }),
  rawEvent("clock", "2026-09-30", { pub_time: "2026-09-30T17:30:00Z", timezone: "UTC", time_precision: "datetime" }),
] });
assert.equal(calendar.events[0].pub_time, null, "date-only events must never acquire a midnight clock");
assert.equal(calendar.events[0].timezone, null);
const events = model.locateCrossAssetEvents(calendar, start, date(29));
assert.equal(events.markers.length, 4);
assert.equal(events.excluded, 2);
assert.equal(events.markers.find(marker => marker.event.id === "clock").date, start, "known clock must be located by Beijing day across UTC boundary");
assert.ok(events.markers.find(marker => marker.event.id === "clock").timeLabel.includes("01:30"));
assert.equal(events.markers.find(marker => marker.event.id === "start").timeLabel.includes("00:00"), false);
assert.equal(model.locateCrossAssetEvents({ ...calendar, status: "unavailable" }, start, date(29)).markers.length, 0);
const render = (component, props) => renderToStaticMarkup(React.createElement(component, props));
let html = render(CrossAssetChart, { series, calendar, startDate: start, endDate: date(29) });
assert.equal((html.match(/<polyline/g) ?? []).length, 3);
assert.ok(html.includes("USD/barrel") && html.includes("USD/oz") && html.includes("坐标指数"));
assert.ok(html.includes("原值 80 USD/barrel") && html.includes("来源 source-BRENT"));
assert.equal(html.includes(version("BRENT", start)), false);
assert.ok(html.includes("事件并列不构成唯一因果证据") && html.includes("仅事件日，时刻／时区未提供"));
html = render(CrossAssetChart, { series: series.map(item => ({ ...item, lineEligible: false })), calendar, startDate: start, endDate: date(29) });
assert.equal((html.match(/<polyline/g) ?? []).length, 0);
assert.doesNotMatch(html, /<circle|<svg/, "unqualified lines must not become a cloud of isolated points");
assert.match(html, /跨资产同日比较[\s\S]*首个观测值[\s\S]*对照日读数[\s\S]*最后观测值/);
assert.equal((html.match(/<option /g) ?? []).length, new Set(series.flatMap(item => item.points.map(point => point.day))).size, "every qualified date is selectable");
assert.ok(!html.includes("NaN") && !html.includes("Infinity"));

// Exercise real hook effects with controllable transports, including responses which ignore abort.
function hookHarness() {
  const cells = []; let cursor = 0; const pendingEffects = [];
  return {
    react: { ...React,
      useState(initial) { const index = cursor++; if (!(index in cells)) cells[index] = typeof initial === "function" ? initial() : initial; return [cells[index], value => { cells[index] = typeof value === "function" ? value(cells[index]) : value; }]; },
      useRef(value) { const index = cursor++; return cells[index] ?? (cells[index] = { current: value }); },
      useEffect(effect, deps) { const index = cursor++; const old = cells[index]; if (!old || deps.some((value, i) => value !== old.deps[i])) { cells[index] = { deps, cleanup: old?.cleanup }; pendingEffects.push(() => { cells[index].cleanup?.(); cells[index].cleanup = effect(); }); } },
    },
    render(hook) { cursor = 0; return hook(); },
    commit() { while (pendingEffects.length) pendingEffects.shift()(); },
  };
}
const pending = [];
const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
const mocks = { "@/adapters/apiClient": { ...api, fetchJson(url, init) {
  return new Promise((resolve, reject) => pending.push({ url, init, resolve, reject }));
} } };
const cross = hookRunner("@/hooks/useMarketMonitor", "useCrossAssetMonitor", mocks, {}, queryClient);
cross.render(); let state = cross.flush();
assert.equal(pending.length, 2);
assert.ok(pending[0].url.includes("timeframe=30D") && pending[0].url.includes("limit=30"));
state.setWindow("90D"); state = cross.flush();
assert.equal(pending[0].init.signal.aborted, true);
assert.equal(state.window, "90D"); assert.equal(state.history, null);
assert.equal(pending.length, 3, "the calendar does not depend on the history window");
assert.ok(pending[2].url.includes("timeframe=90D") && pending[2].url.includes("limit=90"));
pending[0].resolve(fixture()); pending[1].resolve({ status: "available", events: [] });
pending[2].resolve(fixture("90D")); await tick(); state = cross.flush();
assert.equal(state.history.timeframe, "90D"); assert.equal(state.calendar.events.length, 0);
state.setWindow("90D"); state = cross.flush(); assert.equal(state.history.timeframe, "90D");
const daily = hookRunner("@/hooks/useJin10Calendar", "useJin10Calendar", mocks, {}, queryClient);
daily.render(); assert.equal(daily.flush().status, "available");
assert.equal(pending.length, 3, "the calendar panel reuses the same raw response");
daily.unmount();
state.refetch(); state = cross.flush();
assert.equal(state.history, null, "a pending refresh cannot present retained historical data as refreshed");
pending[3].reject(new Error("history unavailable")); pending[4].resolve({ status: "available", events: [] });
await tick(); state = cross.flush();
assert.equal(state.history, null); assert.ok(state.historyError); assert.equal(state.historyLoading, false);
state.refetch(); cross.flush();
pending[5].resolve(fixture()); pending[6].resolve({ status: "available", events: [] });
await tick(); state = cross.flush();
assert.ok(model.crossAssetWindowError(state.history, state.window));
cross.unmount();
const panelLoad = loader({ "@/hooks/useMarketMonitor": { useCrossAssetMonitor: () => state } });
html = render(panelLoad("components/market-monitor/CrossAssetPanel.tsx").CrossAssetPanel, {});
assert.ok(html.includes("历史窗口不可用") && html.includes("响应窗口与请求"));
assert.ok(!html.includes("<svg"), "a successful but mismatched transport must never render a chart");
console.log("Cross-asset contracts PASS: 3 assets, independent bases/units, null gaps, calendar/line gates, identity/version/window rejection, sourced event boundaries/Beijing precision, abort/refresh races and actual rendering");

// Real controls keep the plotted geometry invariant when only the focus scenario changes.
const sceneHarness = hookHarness();
const sceneLoad = loader({ react: sceneHarness.react });
const SceneChart = sceneLoad("components/market-monitor/CrossAssetChart.tsx").CrossAssetChart;
const props = { series, calendar, startDate: start, endDate: date(29) };
const visit = (node, predicate, output = []) => {
  if (Array.isArray(node)) node.forEach(child => visit(child, predicate, output));
  else if (React.isValidElement(node)) { if (predicate(node)) output.push(node); visit(node.props.children, predicate, output); }
  return output;
};
let tree = sceneHarness.render(() => SceneChart(props));
const geometry = node => JSON.stringify(visit(node, node => ["polyline", "circle"].includes(node.type)).map(node => [node.type, node.props.points, node.props.cx, node.props.cy]));
const initialGeometry = geometry(tree);
visit(visit(tree, node => node.props["aria-label"] === "跨资产关注场景")[0], node => node.type === "button")[1].props.onClick();
tree = sceneHarness.render(() => SceneChart(props));
assert.equal(geometry(tree), initialGeometry, "focus scenario must never alter asset numbers, baselines or event positions");
assert.equal(visit(visit(tree, node => node.props["aria-label"] === "跨资产关注场景")[0], node => node.type === "button")[1].props["aria-pressed"], true);
const groups = visit(tree, node => node.type === "g" && typeof node.ref === "function");
let scrolled = false;
groups[0].ref({ scrollIntoView() { scrolled = true; } });
visit(visit(tree, node => node.props.className === "cross-asset-event-strip")[0], node => node.type === "button")[0].props.onClick();
tree = sceneHarness.render(() => SceneChart(props));
assert.equal(scrolled, true, "locating an event must bring its marker into view");
assert.equal(visit(tree, node => node.type === "g" && node.props.className === "cross-asset-event-active").length, 1);

// Presentation states must stay distinct without needing a live API.
const baseState = { window: "30D", history: normalized, calendar, historyLoading: false, calendarLoading: false, historyError: null, calendarError: null, setWindow() {}, refetch() {} };
function renderPanel(overrides) {
  const current = { ...baseState, ...overrides };
  const panel = loader({ "@/hooks/useMarketMonitor": { useCrossAssetMonitor: () => current } })("components/market-monitor/CrossAssetPanel.tsx");
  return render(panel.CrossAssetPanel, {});
}
assert.ok(renderPanel({ history: null, calendar: null, historyLoading: true, calendarLoading: true }).includes("历史窗口加载中"));
assert.ok(renderPanel({ history: null, historyError: "读取失败" }).includes("历史窗口不可用"));
changed = fixture(); changed.series = []; for (const item of Object.values(changed.series_metadata)) item.observations = [];
assert.ok(renderPanel({ history: adapter.normalizeMarketMonitorHistory(changed) }).includes("历史窗口为空"));
changed = fixture(); delete changed.series_metadata.BRENT;
assert.ok(renderPanel({ history: adapter.normalizeMarketMonitorHistory(changed) }).includes("历史部分可用"));
assert.ok(renderPanel({ history: normalized, calendar: { ...calendar, is_stale: true } }).includes("事件窗口陈旧"));
assert.ok(renderPanel({ history: normalized }).includes("历史读取截至时间陈旧"));
console.log("Cross-asset interactions and states PASS: scene invariance, event selection/scroll, loading/error/empty/partial/stale rendering");
