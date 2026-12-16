import assert from "node:assert/strict";
import fs from "node:fs";
import { QueryClient } from "@tanstack/react-query";
import { deferred, hookRunner, tick, loader } from "./strategy-test-harness.mjs";

const adapter = loader({
  "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } },
  "@/adapters/marketMonitor": { fetchMarketMonitorHistory() { throw new Error("network forbidden"); } },
})("@/adapters/macroDetail");

const meeting = {
  meeting_date: "2026-12-16",
  expected_rate_pct: 3.5,
  expected_change_bp: null,
  prob_below_current_target: 0.25,
  prob_at_current_target: 0.65,
  prob_above_current_target: 0.1,
  bins: [{ target_low: 3.5, target_high: 3.75, probability: 0.65 }],
  comparisons: { "1d": { expected_rate_delta_bp: null } },
};

const latestFixture = marker => ({
  snapshot_id: `snapshot-${marker}`,
  as_of: `2026-10-${marker === "one" ? "20" : "21"}T01:00:00Z`,
  source_health: { status: "fresh" },
  status: "available",
  factor: { market_implied_path: { meetings: [meeting] } },
  next_meeting: meeting,
  repricing: { direction: null, strength: null },
});

function historyFixture(marker) {
  return {
    generated_at: `2026-10-${marker === "one" ? "20" : "21"}T01:00:00Z`,
    timeframe: "1M",
    series: [{ date: "2026-10-20", DXY: 101.2, US10Y: 4.1, REAL_10Y: 1.7, T10YIE: null }],
    available_points: 1,
    available_fields: ["DXY", "US10Y", "REAL_10Y"],
    degraded: false,
    message: `fixture-${marker}`,
  };
}

assert.equal(adapter.normalizeMacroFedWatchLatest(latestFixture("one")).next_meeting?.meeting_date, "2026-12-16");
assert.equal(adapter.normalizeMacroFedWatchLatest(latestFixture("one")).next_meeting?.prob_above_current_target, 0.1);
assert.equal(adapter.normalizeMacroFedWatchHistory({ items: [{ snapshot_id: "history-one", as_of: "2026-10-20T00:00:00Z", meetings: [meeting] }] })[0].snapshot_id, "history-one");
assert.equal(adapter.normalizeMacroFedWatchLatest({ factor: { market_implied_path: { meetings: [] } } }).next_meeting, null, "missing policy meetings stay empty");

const resultAsOf = "2026-10-20T09:10:15.123456Z";
const sourceAsOf = "2026-10-20T09:00:01Z";
const archiveRow = { snapshot_id:"snapshot-era", as_of:resultAsOf, source_as_of:sourceAsOf, meetings:[meeting] };
const latest = adapter.normalizeMacroFedWatchLatest({ ...latestFixture("one"), as_of:sourceAsOf,
  factor:{as_of:resultAsOf,market_implied_path:{meetings:[meeting]}} });
assert.equal(latest.result_as_of, resultAsOf); assert.equal(latest.source_as_of, sourceAsOf);
const archive = loader({
  "@/adapters/apiClient": { async fetchJson(path) {
    assert.match(path, /^\/api\/market\/fedwatch\/history\?/);
    const params = new URL(path, "http://localhost").searchParams;
    assert.ok(params.has("as_of"), "pinned history needs the original result cutoff");
    return { items:[archiveRow] };
  } },
})("@/adapters/macroDetail");
assert.equal((await archive.fetchSavedFedWatch("snapshot-era",resultAsOf)).meetings[0].bins[0].probability, 0.65);
assert.equal(await archive.fetchSavedFedWatch("another",resultAsOf), null);
assert.equal(await archive.fetchSavedFedWatch("snapshot-era","2026-10-20T09:10:15.123457Z"), null);
assert.equal(await archive.fetchSavedFedWatch("snapshot-era",sourceAsOf), null);

function browserHarness() {
  const timers = [];
  const listeners = new Map();
  const add = (type, fn) => listeners.set(type, fn);
  const remove = (type, fn) => { if (listeners.get(type) === fn) listeners.delete(type); };
  const document = { visibilityState: "visible", addEventListener: add, removeEventListener: remove };
  const window = {
    setInterval(fn) { timers.push({ fn, active: true }); return timers.length - 1; },
    clearInterval(id) { if (timers[id]) timers[id].active = false; },
    addEventListener: add,
    removeEventListener: remove,
  };
  return {
    document,
    window,
    emit(type) { listeners.get(type)?.(); },
    runTimer() { timers.find(item => item.active)?.fn(); },
    activeTimerCount() { return timers.filter(item => item.active).length; },
  };
}

const marketQueue = [deferred(), deferred(), deferred()];
const latestQueue = [deferred(), deferred(), deferred(), deferred()];
const archiveQueue = [deferred(), deferred(), deferred()];
const [marketInitial, marketRetry, marketCancelled] = marketQueue;
const [latestInitial, latestVisible, latestRetry, latestCancelled] = latestQueue;
const [archiveInitial, archiveRetry, archiveCancelled] = archiveQueue;
const calls = { market: 0, latest: 0, archive: 0 };
const signals = { market: [], latest: [], archive: [] };
const browser = browserHarness();
const mocks = {
  "@/adapters/macroDetail": {
    fetchMacroHistory(signal) { calls.market += 1; signals.market.push(signal); return marketQueue.shift().promise; },
    fetchMacroFedWatchLatest(signal) { calls.latest += 1; signals.latest.push(signal); return latestQueue.shift().promise; },
    fetchMacroFedWatchHistory(_limit, signal) { calls.archive += 1; signals.archive.push(signal); return archiveQueue.shift().promise; },
  },
};
const queryClient = new QueryClient();
const runner = hookRunner("@/hooks/useMacroDetailEvidence", "useMacroDetailEvidence", mocks, {
  window: browser.window,
  document: browser.document,
}, queryClient);

let state = runner.render(true);
runner.flush();
assert.deepEqual(calls, { market: 1, latest: 1, archive: 1 });
assert.ok(signals.market[0] && signals.latest[0] && signals.archive[0], "every macro request receives AbortSignal");

latestInitial.resolve(latestFixture("one"));
await tick();
runner.flush();
state = runner.render();
assert.equal(state.fedwatch.data.snapshot_id, "snapshot-one", "fast policy source renders before slow peers");
assert.equal(state.history.data, null, "slow history remains pending independently");
assert.equal(state.loading, true, "aggregate macro loading remains true until all initial sources settle");

marketInitial.resolve(historyFixture("one"));
archiveInitial.resolve([{ snapshot_id: "archive-one", as_of: "2026-10-20T00:00:00Z", status: "fresh", meetings: [meeting], current_target_range: null }]);
await tick();
runner.flush();
state = runner.render();
assert.equal(state.loading, false);
assert.equal(state.history.data.message, "fixture-one");
assert.equal(state.fedwatch.history.data[0].snapshot_id, "archive-one");

const beforeHidden = { ...calls };
browser.document.visibilityState = "hidden";
browser.runTimer();
browser.emit("visibilitychange");
await tick();
assert.deepEqual(calls, beforeHidden, "hidden macro page must not refresh fast sources");

browser.document.visibilityState = "visible";
browser.emit("visibilitychange");
await tick();
runner.flush();
assert.equal(calls.latest, 2, "visible refresh rereads policy latest");
assert.equal(calls.market, 1, "visible refresh does not reread macro history");
assert.equal(calls.archive, 1, "visible refresh does not reread FedWatch archive");
latestVisible.resolve(latestFixture("two"));
await tick();
runner.flush();
state = runner.render();
assert.equal(state.fedwatch.data.snapshot_id, "snapshot-two");

// An explicit retry refreshes all three read models. A failed source keeps
// the last successful observation and exposes its own error.
state.refetch();
runner.flush();
assert.deepEqual(calls, { market: 2, latest: 3, archive: 2 });
marketRetry.reject(new Error("history unavailable"));
latestRetry.resolve(latestFixture("one"));
archiveRetry.reject(new Error("archive unavailable"));
await tick();
runner.flush();
state = runner.render();
assert.equal(state.history.data.message, "fixture-one", "failed history keeps previous data");
assert.ok(state.history.error);
assert.equal(state.fedwatch.data.snapshot_id, "snapshot-one");
assert.ok(state.fedwatch.history.error);

// A disabled/unmounted page aborts in-flight work and old promises cannot
// repopulate the hook.
state.refetch();
runner.flush();
assert.deepEqual(calls, { market: 3, latest: 4, archive: 3 });
runner.render(false);
state = runner.flush();
assert.equal(state.loading, false);
assert.equal(state.history.data, null);
assert.equal(state.fedwatch.data, null);
assert.equal(state.fedwatch.history.data, null);
assert.equal(signals.market.at(-1).aborted, true);
assert.equal(signals.latest.at(-1).aborted, true);
assert.equal(signals.archive.at(-1).aborted, true);
assert.equal(browser.activeTimerCount(), 0);
runner.unmount();
queryClient.clear();
assert.equal(runner.writesAfterUnmount, 0);

const pageSource = fs.readFileSync(new URL("../src/pages/RatesDollarPage.tsx", import.meta.url), "utf8");
assert.match(pageSource, /useMacroDetailEvidence\(!reportWorkspace\)/, "archived rates must not request latest observations");
assert.match(pageSource, /section === "curve" && <NominalCurve/);
assert.match(pageSource, /section === "policy" && !reportWorkspace && \(\s*<PolicyPricing\s+fedwatch=\{evidence.fedwatch\}/);
assert.match(pageSource, /section === "inflation" && <InflationAndGrowth macro=\{macro\}/);
console.log("Macro detail E1: real read-model normalization, independent loading/error/retained data, visible refresh cadence, abort cleanup, and macro route wiring passed; network calls = 0.");
