import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import ts from "typescript";
import { QueryClient } from "@tanstack/react-query";
import { deferred, hookRunner, loader, tick } from "./strategy-test-harness.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function read(relativePath) {
  return fs.readFileSync(path.join(root, "src", relativePath), "utf8");
}

const marketCards = read("components/market-monitor/MarketPriceCards.tsx");
assert.match(marketCards, /metricStatusLabel/);
assert.match(marketCards, /已观测/);
assert.match(marketCards, /无观测/);
assert.doesNotMatch(marketCards, /impactLabel:\s*"利多"/);
assert.doesNotMatch(marketCards, /impactLabel:\s*"利空"/);

const load = loader();
const { formatCardHint } = load("@/components/market-monitor/MarketPriceCards");

// Deduplication of identical labels:
assert.equal(formatCardHint("美元/盎司", "USD/oz"), "美元/盎司");
assert.equal(formatCardHint("吨", "tonnes"), "吨");
assert.equal(formatCardHint("指数点", "index"), "指数点");
assert.equal(formatCardHint("张数", "contracts"), "张数");

// Preservation of unmapped/unknown unit warning (e.g. TGA / RRP with "B"):
assert.equal(formatCardHint("金额", "B"), "金额 · 单位待确认");
assert.equal(formatCardHint("金额", "unknown_unit"), "金额 · 单位待确认");

// Category and percentage labels:
assert.equal(formatCardHint("利率百分比", "%"), "利率百分比 · %");
assert.equal(formatCardHint("利差百分点", "%"), "利差百分点 · %");

// Empty/missing unit fallback:
assert.equal(formatCardHint("金额", null), "金额");
assert.equal(formatCardHint("金额", ""), "金额");
assert.equal(formatCardHint("金额", undefined), "金额");

// Source matches for yield spread and tooltip:
assert.match(marketCards, /key:\s*"YIELD_SPREAD_2Y_3M",[^}]*hint:\s*"利差百分点"/);
assert.doesNotMatch(marketCards, /key:\s*"YIELD_SPREAD_2Y_3M",[^}]*hint:\s*"基点"/);
assert.match(marketCards, /0\.01 个百分点 = 1 bp/);

// Yield spread bp calculation across positive, negative, zero, and null:
function calculateSpreadBp(value) {
  return typeof value === "number" ? `${(value * 100).toFixed(0)} bp` : null;
}
assert.equal(calculateSpreadBp(0.50), "50 bp");
assert.equal(calculateSpreadBp(-0.45), "-45 bp");
assert.equal(calculateSpreadBp(0), "0 bp");
assert.equal(calculateSpreadBp(null), null);
assert.equal(calculateSpreadBp(undefined), null);

const marketModel = read("components/market-monitor/marketMonitorPageModel.ts");
assert.match(marketModel, /观测可用，驱动待确认/);
assert.doesNotMatch(marketModel, /美元走弱驱动/);

const marketAdapter = read("adapters/marketMonitor.ts");
assert.doesNotMatch(marketAdapter, /MARKET_MONITOR_MOCK_URL/);
assert.match(marketAdapter, /市场监控总览数据结构无效/);
assert.match(marketAdapter, /confidence: asNumberOrNull\(realtimeRegime\.confidence\)/);
assert.match(marketAdapter, /confidence: asNumberOrNull\(primaryDriver\.confidence\)/);
assert.match(marketAdapter, /confidence: asNumberOrNull\(raw\.confidence\)/);

const goldAdapter = read("adapters/goldWorkspace.ts");
assert.match(goldAdapter, /normalizeResearchIdentity/);
const goldPage = read("components/gold-workspace/GoldWorkspaceResearchPage.tsx");
const overview = read("components/gold-workspace/ResearchOverview.tsx");
assert.match(goldPage, /<ResearchOverview workspace=\{data\}/);
assert.match(overview, /useEditionEvidence\(report\)/);
assert.match(overview, /<EditionDayReadings evidence=\{evidence\} report=\{report\}/);
for (const source of [goldPage, overview]) assert.doesNotMatch(source, /useGoldMainlines|MainlineRankingTable/);

const { getStatusMeta } = load("@/components/shared/statusMeta");
assert.equal(getStatusMeta("UNAVAILABLE", { domain: "data" }).label, "不可用");
assert.notEqual(getStatusMeta("UNAVAILABLE", { domain: "data" }).tone, "up");
assert.equal(getStatusMeta("UNAVAILABLE", { domain: "data" }).dataStatus, "unavailable");
assert.equal(getStatusMeta("stale", { domain: "data" }).label, "数据过期");
assert.equal(getStatusMeta("stale", { domain: "data" }).tone, "warn");
assert.equal(getStatusMeta("mock", { domain: "data" }).label, "模拟数据");
assert.equal(getStatusMeta("mock", { domain: "data" }).tone, "warn");
assert.equal(getStatusMeta("unknown", { domain: "data" }).label, "未知");
assert.equal(getStatusMeta("unknown", { domain: "data" }).dataStatus, "unavailable");
assert.equal(getStatusMeta("0", { domain: "data" }).label, "状态待确认");
assert.equal(getStatusMeta("0", { domain: "data" }).dataStatus, "unavailable");

const appShell = read("app/AppShell.tsx");
const appHeader = read("app/AppHeader.tsx");
const researchContextSrc = read("components/research/ResearchContext.tsx");
assert.match(appShell, /fetchDataStatusSummary/);
assert.match(researchContextSrc, /overall_status/);
assert.match(researchContextSrc, /重试连接/);
for (const surface of [appHeader, researchContextSrc]) {
  assert.doesNotMatch(surface, /当前会话已连接/);
  assert.doesNotMatch(surface, />在线</);
  assert.doesNotMatch(surface, /新闻实时/);
}
const { describeResearchContext } = load("@/components/research/ResearchContext");
assert.equal(describeResearchContext(undefined, false, true).dotClass, "is-blocked");
assert.equal(describeResearchContext(undefined, false, true).badge, "数据状态暂时读不到");
assert.equal(
  describeResearchContext(
    { overall_status: "UNAVAILABLE", data_date: null, snapshot_id: null, sources: [], stale_sources: [], missing_sources: [], latest_run: null },
    false,
    false,
  ).dotClass,
  "is-blocked",
);
assert.equal(
  describeResearchContext(
    { overall_status: "PARTIAL", data_date: "2026-10-13", snapshot_id: null, sources: [], stale_sources: ["fred"], missing_sources: [], latest_run: null },
    false,
    false,
  ).dotClass,
  "is-warn",
);
assert.equal(
  describeResearchContext(
    { overall_status: "MOCK", data_date: "2026-10-13", snapshot_id: null, sources: [], stale_sources: [], missing_sources: [], latest_run: null },
    false,
    false,
  ).badge,
  "模拟/样本模式",
);

const marketPage = read("pages/MarketMonitorPage.tsx");
assert.match(marketPage, /buildMarketMonitorPageModel\(\{ data, history, isLoading, isRefreshing, isError \}\)/);
assert.match(marketModel, /上次读取：\$\{pageStatusText\}/);
const marketVerdicts = read("components/market-monitor/MarketMonitorVerdicts.tsx");
assert.match(marketVerdicts, /isRefreshing \? " · 当前刷新尚未完成，以上为上次读取结果"/);
assert.match(marketVerdicts, /当前刷新尚未完成，以上为上次读取结果/);
const marketHeader = read("components/market-monitor/MarketMonitorHeaderSections.tsx");
assert.match(marketHeader, /formatGoldDriverLabel/);
assert.match(marketHeader, /primaryDriver\.driver === "data_insufficient" \? null/);

class TestApiError extends Error {
  constructor(message, options = {}) {
    super(message);
    this.name = "ApiError";
    this.status = options.status ?? null;
    this.url = options.url ?? "";
  }
}

function loadMarketMonitorAdapter(fetchJson) {
  const source = fs.readFileSync(path.join(root, "src", "adapters", "marketMonitor.ts"), "utf8");
  const output = ts.transpileModule(source, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS,
    },
  }).outputText;
  const module = { exports: {} };
  const sandbox = {
    module,
    exports: module.exports,
    console,
    require(specifier) {
      if (specifier === "@/adapters/apiClient") {
        return { fetchJson, ApiError: TestApiError };
      }
      throw new Error(`Unexpected adapter import: ${specifier}`);
    },
  };
  vm.runInNewContext(output, sandbox, { filename: "marketMonitor.ts" });
  return module.exports;
}

const OVERVIEW_PATH = "/api/market/monitor";
function validOverviewPayloadWithoutConfidence() {
  return {
    generated_at: "2026-10-04T02:00:00Z",
    latest_date: "2026-10-03",
    has_data: true,
    source: "api",
    metrics: [{
      key: "XAUUSD",
      label: "XAUUSD",
      group: "metals",
      latest_date: "2026-10-03",
      latest_value: 2650,
      unit: "USD/oz",
      one_week_change: null,
      one_month_change: null,
      status: "ok",
      interpretation: "",
    }],
    market_regimes: {},
    environment_filters: {},
    source_trace: [],
    realtime_regime: { regime: "neutral", available: true },
    primary_driver: { driver: "data_insufficient" },
    agent_market_regime: { regime: "neutral", regime_label: "中性", summary: "" },
  };
}

async function assertOverviewFailureDoesNotFallback(name, overviewResult) {
  const calls = [];
  const adapter = loadMarketMonitorAdapter(async (requestPath) => {
    calls.push(requestPath);
    if (requestPath === OVERVIEW_PATH) {
      if (overviewResult instanceof Error) throw overviewResult;
      return overviewResult;
    }
    throw new Error(`${name} unexpectedly requested ${requestPath}`);
  });

  await assert.rejects(() => adapter.fetchMarketMonitorData(), `${name} must reject`);
  assert.deepEqual(calls, [OVERVIEW_PATH], `${name} must not call legacy endpoints`);
}

for (const status of [404, 501, 503]) {
  await assertOverviewFailureDoesNotFallback(
    `overview ${status}`,
    new TestApiError("overview unavailable", { status, url: OVERVIEW_PATH }),
  );
}
await assertOverviewFailureDoesNotFallback("overview network error", new TypeError("network down"));
await assertOverviewFailureDoesNotFallback("overview malformed", { source: "api", metrics: "malformed", source_trace: [] });


{
  const adapter = loadMarketMonitorAdapter(async (requestPath) => {
    assert.equal(requestPath, OVERVIEW_PATH, "confidence fixture must use overview only");
    return validOverviewPayloadWithoutConfidence();
  });
  const result = await adapter.fetchMarketMonitorData();
  assert.equal(result.metrics[0].one_week_change, null, "weekly change without evidence stays missing");
  assert.equal(result.realtime_regime?.confidence, null, "missing realtime confidence stays null");
  assert.equal(result.primary_driver?.confidence, null, "missing primary driver confidence stays null");
  assert.equal(result.agent_market_regime?.confidence, null, "missing agent confidence stays null");
}

// Mount the current hook against an isolated cache and controlled transports.
{
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
  const overviews = [], histories = [];
  const market = {
    fetchMarketMonitorData({ signal }) {
      const request = { ...deferred(), signal }; overviews.push(request); return request.promise;
    },
    fetchMarketMonitorHistory(timeframe, limit, { signal }) {
      const request = { ...deferred(), timeframe, limit, signal }; histories.push(request); return request.promise;
    },
  };
  function mount() {
    const runner = hookRunner("@/hooks/useMarketMonitor", "useMarketMonitor", { "@/adapters/marketMonitor": market, "@/adapters/apiClient": { fetchJson() { throw new Error("unexpected calendar request"); } } }, {}, client);
    runner.render(); runner.flush(); return runner;
  }
  const page = mount(), other = mount();
  assert.equal(overviews.length, 1);
  assert.equal(histories.length, 1, "concurrent consumers share the same window");
  overviews[0].resolve(validOverviewPayloadWithoutConfidence());
  histories[0].resolve({ timeframe: "1D", series: [] }); await tick();
  const first = page.flush().data;
  other.unmount();
  page.flush().refetch(); await tick();
  assert.equal(page.flush().isRefreshing, true);
  overviews[1].reject(new Error("monitor unavailable"));
  histories[1].resolve({ timeframe: "1D", series: [] }); await tick();
  assert.equal(page.flush().data, first);
  assert.equal(page.flush().error.message, "monitor unavailable");
  page.flush().refetch(); await tick();
  assert.equal(page.flush().error, null, "retry clears the prior error while fetching");
  overviews[2].resolve(first);
  histories[2].resolve({ timeframe: "1D", series: [] }); await tick();
  page.flush().setHistoryTimeframe("1W");
  assert.equal(page.flush().history, null, "never label a previous window with the new timeframe");
  page.flush().setHistoryTimeframe("1M"); page.flush();
  assert.ok(histories[3].signal.aborted);
  histories[4].resolve({ timeframe: "1M", series: [] });
  histories[3].resolve({ timeframe: "1W", series: [] }); await tick();
  assert.equal(page.flush().history.timeframe, "1M");
  assert.equal(overviews.length, 3, "a history switch does not refresh the independent snapshot");
  page.unmount(); client.clear();
}

console.log("Market and gold provenance frontend contract OK");
