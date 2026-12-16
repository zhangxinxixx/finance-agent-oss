import assert from "node:assert/strict";
import { loader, React, renderToStaticMarkup, liveModel, liveRaw } from "./strategy-test-harness.mjs";

const load = loader();
const { StrategyLevelMap } = load("@/components/strategy/StrategyLevelMap");
const { StrategyConditionMatrix } = load("@/components/strategy/StrategyConditionMatrix");
const data = await liveModel();
data.live_market.price = 2800;
data.active_scenario = "long";
data.market_state.nearest_level = null;
data.market_state.key_levels = [
  { role: "primary_support", coordinate_space: "XAUUSD spot", reference_price: 2796 },
  { role: "primary_resistance", coordinate_space: "XAUUSD spot", reference_price: 2801 },
  { role: "secondary_support", coordinate_space: "XAUUSD spot", band: { lower: 2780, upper: 2790 } },
  { role: "tail_protection", coordinate_space: "GC futures", reference_price: 9999 },
  { role: "tail_protection", instrument: "GC futures", reference_price: 8888 },
];
data.setups[0].entry_zone = [2798, 2802];
data.setups[0].invalidation_level = 2796;
data.setups[0].stop_reference = 2795;
data.setups[0].targets = [{ label: "TP1", price: 2803, source_role: null }];
data.no_trade.range = null;
let html = renderToStaticMarkup(React.createElement(StrategyLevelMap, { data, blocked: false, reviewOnly: false }));
for (const label of ["主支撑", "主压力", "2,796.00", "2,801.00", "2,798.00 – 2,802.00", "2,780.00 – 2,790.00", "目标1（TP1）"]) assert.ok(html.includes(label), label);
assert.doesNotMatch(html, /次级支撑：2,785\.00/, "band midpoint is a visual anchor, never a supplied single-price level");
assert.ok(!html.includes("9,999"), "GC futures must not enter the spot axis or labels");
assert.ok(!html.includes("8,888"), "instrument metadata alone must exclude GC from the spot axis");
assert.ok(!html.includes("<iframe"));
assert.match(html, /tabindex="0"/, "data points expose keyboard inspection");
assert.match(html, /结构参考位/, "the structure role has a matching legend entry");
const supportCircle = html.match(/data-marker-id="structure-0"[\s\S]*?<circle cx="([^"]+)"/)?.[1];
const invalidationCircle = html.match(/data-marker-id="invalidation"[\s\S]*?<circle cx="([^"]+)"/)?.[1];
assert.ok(supportCircle && invalidationCircle, "coincident structure and risk roles remain rendered");
assert.notEqual(supportCircle, invalidationCircle, "coincident roles use separate visual tracks");
const invalidationMark = html.match(/data-marker-id="invalidation"[\s\S]*?<\/g>/)?.[0] ?? "";
assert.match(invalidationMark, /stroke:var\(--market-down\)/, "risk leader keeps the risk color");
assert.match(invalidationMark, /fill:var\(--market-down\)/, "risk point and label keep the risk color");
const valueYs = [...html.matchAll(/<text x="(140|438)" y="([^"]+)" class="chart-value"/g)].map(match => ({ lane: match[1], y: Number(match[2]) }));
for (const lane of ["140", "438"]) {
  const ys = valueYs.filter(item => item.lane === lane).map(item => item.y).sort((a, b) => a - b);
  for (let index = 1; index < ys.length; index += 1) assert.ok(ys[index] - ys[index - 1] >= 37, "nearby prices retain distinct label rows");
}
html = renderToStaticMarkup(React.createElement(StrategyLevelMap, { data, blocked: true, reviewOnly: true }));
assert.match(html, /上次观测 · 仅供复盘/);
assert.match(html, /当前资格已降级/);
const nearestRaw = liveRaw();
nearestRaw.market_state.nearest_level = { value: 9999, source_level: { coordinate_space: "GC futures", instrument: "GCZ26" } };
const nonSpot = await liveModel(nearestRaw);
assert.equal(nonSpot.market_state.nearest_level.coordinate_space, "GC futures");
html = renderToStaticMarkup(React.createElement(StrategyLevelMap, { data: nonSpot, blocked: true, reviewOnly: true }));
assert.doesNotMatch(html, /9,999/, "nearest-level source metadata must survive the adapter and stay outside the spot map");

data.market_state.confirmation_15m = null;
data.feasibility.execution_ready = true; // Retained historical field cannot restore a green execution icon.
html = renderToStaticMarkup(React.createElement(StrategyConditionMatrix, {
  data, blocked: true, reviewOnly: true, qualification: { blocked: true, displayStatus: "WAITING", reason: "刷新失败" },
}));
assert.match(html, /15m 确认/);
assert.match(html, /未提供/);
assert.doesNotMatch(html, /lucide-circle-check/);
assert.match(html, /条件文本/);
assert.match(html, /研究依据/);
assert.match(html, /正式日结基线 G/);
assert.ok(html.indexOf("正式日结基线 G") > html.indexOf("strategy-condition-identity"), "the technical G label stays in the evidence details");
assert.match(html, /缺少独立条件/);
assert.doesNotMatch(html, /后端明确未确认|有后端字段/);

const sparse = await liveModel();
sparse.live_market.price = 2800;
sparse.market_state.nearest_level = null;
sparse.market_state.key_levels = [];
sparse.active_scenario = "no_trade";
sparse.setups = sparse.setups.map((setup) => ({ ...setup, entry_zone: null, invalidation_level: null, stop_reference: null, targets: [] }));
sparse.no_trade.range = null;
html = renderToStaticMarkup(React.createElement(StrategyLevelMap, { data: sparse, blocked: false, reviewOnly: false }));
assert.match(html, /strategy-level-map-canvas is-sparse/, "a single quote remains explicitly sparse");
assert.match(html, /strategy-level-map-svg is-sparse/);
const sparseHeight = Number(html.match(/style="height:([\d.]+)px"/)?.[1]);
assert.ok(sparseHeight >= 280 && sparseHeight <= 400, "a sparse map still provides a readable strategy plotting area");
assert.equal((html.match(/data-marker-id=/g) ?? []).length, 1, "the larger plot must not invent missing levels");
console.log("Strategy analysis charts passed: spot levels, exact ranges, GC isolation, coincident risk/structure tracks, sparse quote map, near-price label lanes, keyboard marks and degraded/missing condition states; real network calls = 0.");
