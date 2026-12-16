import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { loader, React, renderToStaticMarkup } from "./strategy-test-harness.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(resolve(root, "src/components/market-monitor/GoldOrderflowTimeChart.tsx"), "utf8");
const css = readFileSync(resolve(root, "src/components/market-monitor/gold-orderflow-plot.css"), "utf8");
const load = loader();
const chart = load("@/components/market-monitor/GoldOrderflowTimeChart");
const {
  GoldOrderflowTimeChart, classifyFlowPrint, formatOrderflowReadout, formatSignedQuantity,
  linkMidRuns, nextPinnedTime, recentFiveMinuteSpan, reduceOrderflowKey, GOLD_ORDERFLOW_PLOT_HEIGHT,
} = chart;

const start = Date.UTC(2026, 10, 28, 6, 0, 0) / 1000;
const minute = (patch) => ({
  mid: null, delta: null, pressure: null, obi: null, buy: null, sell: null, trades: null,
  state: "unavailable", segment: null, ...patch,
});
const venue = (points, patch) => ({
  market: "bitfinex_xaut_usd", name: "Bitfinex", symbol: "XAUT/USD", base: "XAUT", quote: "USD",
  group: "spot", points, ...patch,
});
const render = (props) => renderToStaticMarkup(React.createElement(GoldOrderflowTimeChart, props));

assert.ok(GOLD_ORDERFLOW_PLOT_HEIGHT >= 260 && GOLD_ORDERFLOW_PLOT_HEIGHT <= 290);
assert.match(css, /height:\s*276px/);
assert.match(css, /font-size:\s*12px/);
assert.match(css, /tabular-nums/);
assert.match(css, /var\(--chart-gold\)/);
assert.match(css, /var\(--market-up\)/);
assert.match(css, /var\(--market-down\)/);
assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}/);
assert.doesNotMatch(source, /#[0-9a-fA-F]{3,8}/);

assert.equal(classifyFlowPrint(null).kind, "missing");
assert.equal(classifyFlowPrint(minute({ state: "unavailable", delta: 2, trades: 4 })).kind, "missing");
assert.equal(classifyFlowPrint(minute({ state: "quiet", delta: 0, trades: 0 })).kind, "quiet");
assert.equal(classifyFlowPrint(minute({ state: "balanced", delta: 0, trades: 3 })).kind, "zero");
assert.equal(classifyFlowPrint(minute({ state: "buy", delta: 1.5, trades: 3 })).kind, "positive");
assert.equal(classifyFlowPrint(minute({ state: "sell", delta: -0.25, trades: 2 })).kind, "negative");
assert.equal(classifyFlowPrint(minute({ state: "buy", delta: null, trades: 2 })).kind, "missing");
assert.equal(formatSignedQuantity(1.5), "+1.5");
assert.equal(formatSignedQuantity(-0.25), "−0.25");
assert.equal(formatSignedQuantity(0), "0");

const quiet = formatOrderflowReadout(venue([]), start, minute({ state: "quiet", delta: 0, trades: 0, buy: 0, sell: 0, mid: 2650.5, segment: "a" }));
assert.match(quiet, /11\/28 14:00 北京时间 · Bitfinex · XAUT\/USD/);
assert.match(quiet, /中间价 2,650\.50 USD/);
assert.match(quiet, /Delta 无成交/);
assert.match(quiet, /主动买 无成交/);
assert.match(quiet, /成交 0 条/);
assert.doesNotMatch(quiet, /Delta 0/);
const zero = formatOrderflowReadout(venue([]), start, minute({ state: "balanced", delta: 0, trades: 4, buy: 1, sell: 1, mid: 2650.5, segment: "a" }));
assert.match(zero, /Delta 0 XAUT/);
assert.match(zero, /主动买 1 XAUT/);
assert.match(zero, /成交 4 条/);
const missing = formatOrderflowReadout(venue([]), start, null);
assert.match(missing, /中间价 缺失/);
assert.match(missing, /Delta 缺失/);
assert.match(missing, /主动买 缺失/);
assert.match(missing, /主动卖 缺失/);
assert.match(missing, /成交 缺失/);
const signed = formatOrderflowReadout(venue([]), start, minute({ state: "sell", delta: -0.25, trades: 2, buy: 0.5, sell: 0.75, mid: 2650.125, segment: "a" }));
assert.match(signed, /中间价 2,650\.125 USD/);
assert.match(signed, /Delta −0\.25 XAUT/);
assert.match(signed, /主动卖 0\.75 XAUT/);

const runsOf = (times, points) => JSON.stringify(linkMidRuns(times, points).map(run => run.map(item => item.index)));
const pair = [minute({ mid: 100, segment: "a" }), minute({ mid: 101, segment: "a" })];
assert.equal(runsOf([start, start + 60], pair), "[[0,1]]");
assert.equal(runsOf([start, start + 60, start + 120], [pair[0], null, pair[1]]), "[[0],[2]]");
assert.equal(runsOf([start, start + 180], pair), "[[0],[1]]");
assert.equal(runsOf([start, start + 60], [minute({ mid: 100, segment: null }), minute({ mid: 101, segment: null })]), "[[0],[1]]");
assert.equal(runsOf([start, start + 60, start + 120, start + 180], [
  minute({ mid: 1, segment: "a" }), minute({ mid: 2, segment: "a" }), minute({ mid: 3, segment: "b" }), minute({ mid: 4, segment: "b" }),
]), "[[0,1],[2,3]]");

const quarterHour = Array.from({ length: 15 }, (_, index) => start + index * 60);
assert.equal(JSON.stringify(recentFiveMinuteSpan(quarterHour)), JSON.stringify({ start: 10, end: 14 }));
assert.equal(recentFiveMinuteSpan(quarterHour.slice(0, 5)), null);
const gapped = [0, 60, 120, 180, 300, 360, 420, 480].map(second => start + second);
const gappedSpan = recentFiveMinuteSpan(gapped);
assert.equal(gapped[gappedSpan.start], start + 300);
assert.equal(gapped[gappedSpan.end], start + 480);
assert.ok(!gapped.includes(start + 240));

const keyOf = (key, index, count) => JSON.stringify(reduceOrderflowKey(key, index, count));
assert.equal(keyOf("ArrowRight", -1, 15), JSON.stringify({ type: "inspect", index: 14 }));
assert.equal(keyOf("ArrowLeft", -1, 15), JSON.stringify({ type: "inspect", index: 13 }));
assert.equal(keyOf("ArrowRight", 14, 15), JSON.stringify({ type: "inspect", index: 14 }));
assert.equal(keyOf("Home", 8, 15), JSON.stringify({ type: "inspect", index: 0 }));
assert.equal(keyOf("End", 0, 15), JSON.stringify({ type: "inspect", index: 14 }));
assert.equal(keyOf("Enter", -1, 15), JSON.stringify({ type: "inspect", index: 14 }));
assert.equal(keyOf("Escape", 4, 15), JSON.stringify({ type: "clear" }));
assert.equal(keyOf("Tab", 4, 15), JSON.stringify({ type: "none" }));
assert.equal(nextPinnedTime(null, start), start);
assert.equal(nextPinnedTime(start, start), null);
assert.equal(nextPinnedTime(start, start + 60), start + 60);

const points = quarterHour.map((time, index) => {
  if (index === 4) return null;
  if (index === 7) return minute({ state: "quiet", mid: 2650, delta: 0, trades: 0, buy: 0, sell: 0, segment: "book" });
  if (index === 8) return minute({ state: "balanced", mid: 2651, delta: 0, trades: 4, buy: 1, sell: 1, segment: "book" });
  const delta = index === 3 ? 2 : index === 6 ? -1 : 0.2;
  return minute({
    state: delta < 0 ? "sell" : "buy", mid: 2650 + index, delta, trades: 3, buy: 1, sell: 0.5, segment: index < 9 ? "book" : "next",
  });
});
let html = render({ times: quarterHour, venue: venue(points), activeTime: start, onInspect() {} });
assert.equal((html.match(/tabindex=/g) ?? []).length, 1);
assert.doesNotMatch(html, /role="tab"|<button/);
assert.match(html, /height="276"/);
assert.match(html, /viewBox="0 0 \d+ 276"/);
assert.equal((html.match(/data-panel="mid"/g) ?? []).length, 1);
assert.equal((html.match(/data-panel="delta"/g) ?? []).length, 1);
assert.equal((html.match(/data-axis="time"/g) ?? []).length, 1);
assert.match(html, /data-axis="quote"[^>]*>USD</);
assert.match(html, /data-axis="base"[^>]*>XAUT</);
assert.match(html, /data-readout="true">11\/28 14:00 北京时间 · Bitfinex · XAUT\/USD/);
assert.match(html, /14:00/);
assert.match(html, /14:14/);
assert.match(html, /data-recent-from="\d+" data-recent-to="\d+"/);
const recentFrom = Number(html.match(/data-recent-from="(\d+)"/)[1]);
const recentTo = Number(html.match(/data-recent-to="(\d+)"/)[1]);
assert.equal(recentFrom, quarterHour[10]);
assert.equal(recentTo, quarterHour[14]);
assert.match(html, /data-recent-label="近5分钟"/);
assert.match(html, /class="gold-orderflow-mid"/);
assert.match(html, /class="gold-orderflow-delta-up"/);
assert.match(html, /class="gold-orderflow-delta-down"/);
assert.match(html, /data-print="quiet"/);
assert.match(html, /data-print="zero"/);
assert.match(html, /data-print="missing"/);
assert.match(html, /data-run="0-1-2-3"/);
assert.doesNotMatch(html, /data-run="[^"]*3-5/);
assert.match(html, new RegExp(`data-time="${start}" data-print="positive" data-active="true"`));
assert.equal((html.match(/data-active="true"/g) ?? []).length, 1);
const up = html.match(/class="gold-orderflow-delta-up"[^>]*data-y="([^"]+)" data-zero-y="([^"]+)"/);
assert.ok(up && Number(up[1]) < Number(up[2]), "a positive print is drawn above the zero line");
const down = html.match(/class="gold-orderflow-delta-down"[^>]*data-y="([^"]+)" data-zero-y="([^"]+)"[^>]*height="([^"]+)"/);
assert.ok(down && Number(down[1]) === Number(down[2]) && Number(down[3]) > 0, "a negative print hangs below the zero line");
const midPanel = html.slice(html.indexOf('data-panel="mid"'), html.indexOf('data-panel="delta"'));
const deltaPanel = html.slice(html.indexOf('data-panel="delta"'), html.indexOf('data-axis="time"'));
assert.doesNotMatch(midPanel, /gold-orderflow-delta/);
assert.match(deltaPanel, /gold-orderflow-delta-up/);
assert.doesNotMatch(deltaPanel, /gold-orderflow-mid"/);

html = render({
  times: [start, start + 60, start + 120, start + 180],
  venue: venue([
    minute({ mid: 10, segment: "a", state: "quiet" }),
    minute({ mid: 11, segment: "a", state: "quiet" }),
    minute({ mid: 12, segment: "b", state: "quiet" }),
    minute({ mid: 13, segment: "b", state: "quiet" }),
  ], { quote: "USDT", base: "XAU", symbol: "XAU/USDT", group: "linear_perpetual", name: "Binance" }),
  activeTime: null,
  onInspect() {},
});
assert.match(html, /data-run="0-1"/);
assert.match(html, /data-run="2-3"/);
assert.doesNotMatch(html, /data-run="0-1-2/);
assert.match(html, /data-axis="quote"[^>]*>USDT</);
assert.match(html, /data-axis="base"[^>]*>XAU</);
assert.match(html, /data-readout="true"><\/p>/);
assert.doesNotMatch(html, /data-recent-from/);
const isolated = render({
  times: [start, start + 60, start + 120],
  venue: venue([minute({ mid: 10, segment: "a", state: "buy" }), null, minute({ mid: 12, segment: "a", state: "buy" })]),
  activeTime: null,
  onInspect() {},
});
assert.equal((isolated.match(/data-isolated="true"/g) ?? []).length, 2);
assert.doesNotMatch(isolated, /class="gold-orderflow-mid"/);

html = render({ times: [], venue: venue([]), activeTime: null, onInspect() {} });
assert.match(html, /这一窗口没有分钟/);
assert.doesNotMatch(html, /tabindex=/);

console.log("gold orderflow time chart ok");
