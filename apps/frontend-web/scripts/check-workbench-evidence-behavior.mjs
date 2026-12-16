import { QueryClient } from "@tanstack/react-query";
import assert from "node:assert/strict";
import { deferred, hookRunner, tick } from "./strategy-test-harness.mjs";

const ok = value => () => Promise.resolve(value);
const fail = message => () => Promise.reject(new Error(message));
const pending = request => () => request.promise;

function take(queue, label) {
  const next = queue.shift();
  assert.ok(next, `unexpected extra ${label} request`);
  return next();
}

function evidenceFixtures() {
  const meeting = {
    meeting_date: "2026-12-16",
    expected_rate_pct: 3.5,
    expected_change_bp: 0,
    cut_probability: null,
    hold_probability: 0.7,
    hike_probability: null,
    bins: [{ target_low: 3.5, target_high: 3.75, probability: 0.7 }],
    comparisons: { "1d": { expected_rate_delta_bp: 0 }, "1w": { expected_rate_delta_bp: 0 }, "1m": { expected_rate_delta_bp: 0 } },
  };
  const latest = marker => ({
    snapshot_id: `fed-${marker}`,
    as_of: `2026-10-${marker === "one" ? "20" : "21"}T01:00:00Z`,
    source_health: { status: "fresh" },
    status: "available",
    factor: { market_implied_path: { meetings: [meeting] } },
    next_meeting: meeting,
    year_end: meeting,
    repricing: { direction: null, strength: null },
  });
  const market = marker => ({
    generated_at: `2026-10-${marker === "one" ? "20" : "21"}T01:00:00Z`,
    timeframe: "1M",
    series: [],
    available_points: 0,
    available_fields: [],
    degraded: false,
    message: `fixture-${marker}`,
  });
  const fedHistory = marker => ({
    as_of: `2026-10-${marker === "one" ? "20" : "21"}T01:00:00Z`,
    items: [{ snapshot_id: `fed-history-${marker}`, as_of: `2026-10-${marker === "one" ? "20" : "21"}T00:00:00Z`, status: "fresh", meetings: [meeting] }],
  });
  const calendar = marker => ({ generated_at: `2026-10-${marker === "one" ? "20" : "21"}T01:00:00Z`, status: "available", events: [], freshness: null });
  return { meeting, latest, market, fedHistory, calendar, cme: marker => ({ status: "partial", marker }) };
}

function createBrowser() {
  const timers = [];
  const listeners = new Map();
  const add = (type, fn) => listeners.set(type, fn);
  const remove = (type, fn) => { if (listeners.get(type) === fn) listeners.delete(type); };
  const document = {
    visibilityState: "visible",
    addEventListener: add,
    removeEventListener: remove,
  };
  const window = {
    setInterval(fn) {
      const entry = { fn, active: true };
      timers.push(entry);
      return timers.length - 1;
    },
    clearInterval(id) { if (timers[id]) timers[id].active = false; },
    addEventListener: add,
    removeEventListener: remove,
  };
  return {
    document,
    window,
    emit(type) { listeners.get(type)?.(); },
    runTimer() { timers.filter(entry => entry.active).at(-1)?.fn(); },
    activeTimerCount() { return timers.filter(entry => entry.active).length; },
  };
}

async function settle(runner) {
  for (let index = 0; index < 4; index += 1) {
    await tick();
    runner.flush();
  }
  return runner.flush();
}

const fixtures = evidenceFixtures();
const initialMarket = deferred();
const initialHistory = deferred();
const cancellationMain = [deferred(), deferred(), deferred(), deferred()];
const cancellationHistory = deferred();
const marketQueue = [
  pending(initialMarket),
  fail("market monitor unavailable"),
  ok(fixtures.market("two")),
  ok(fixtures.market("three")),
  ok(fixtures.market("four")),
  pending(cancellationMain[0]),
];
const latestQueue = [
  ok(fixtures.latest("one")),
  fail("FedWatch latest unavailable"),
  ok(fixtures.latest("two")),
  ok(fixtures.latest("three")),
  ok(fixtures.latest("four")),
  pending(cancellationMain[1]),
];
const cmeQueue = [
  ok(fixtures.cme("one")),
  ok(fixtures.cme("two")),
  ok(fixtures.cme("three")),
  ok(fixtures.cme("four")),
  ok(fixtures.cme("five")),
  pending(cancellationMain[2]),
];
const calendarQueue = [
  ok(fixtures.calendar("one")),
  fail("calendar unavailable"),
  ok(fixtures.calendar("two")),
  ok(fixtures.calendar("three")),
  ok(fixtures.calendar("four")),
  pending(cancellationMain[3]),
];
const fedHistoryQueue = [pending(initialHistory), fail("FedWatch archive unavailable"), ok(fixtures.fedHistory("two")), pending(cancellationHistory)];
const calls = { market: 0, latest: 0, cme: 0, calendar: 0, fedHistory: 0 };
const browser = createBrowser();
const signals = { market: [], latest: [], cme: [], calendar: [], fedHistory: [] };
const mocks = {
  "@/adapters/marketMonitor": {
    fetchMarketMonitorHistory(_timeframe, _limit, init) { calls.market += 1; signals.market.push(init?.signal); return take(marketQueue, "market history"); },
  },
  "@/adapters/cmeOptions": {
    fetchCMEOptionsDecision(_date, init) { calls.cme += 1; signals.cme.push(init?.signal); return take(cmeQueue, "CME decision"); },
  },
  "@/adapters/apiClient": {
    fetchJson(path, init) {
      if (path === "/api/market/fedwatch/latest") { calls.latest += 1; signals.latest.push(init?.signal); return take(latestQueue, "FedWatch latest"); }
      if (path === "/api/market/fedwatch/history?limit=30") { calls.fedHistory += 1; signals.fedHistory.push(init?.signal); return take(fedHistoryQueue, "FedWatch history"); }
      if (path === "/api/events/calendar-summary") { calls.calendar += 1; signals.calendar.push(init?.signal); return take(calendarQueue, "calendar"); }
      throw new Error(`unexpected endpoint ${path}`);
    },
  },
};
const runner = hookRunner("@/hooks/useWorkbenchEvidence", "useWorkbenchEvidence", mocks, {
  window: browser.window,
  document: browser.document,
}, new QueryClient());

let state = runner.render(true);
runner.flush();
assert.equal(calls.market, 1);
assert.equal(calls.latest, 1);
assert.equal(calls.cme, 1);
assert.equal(calls.calendar, 1);
assert.equal(calls.fedHistory, 1, "FedWatch archive loads once on mount");
assert.equal(state.fedwatch.history.isLoading, true);
await tick();
runner.flush();
state = runner.render();
assert.equal(state.cme.data.marker, "one", "fast source becomes available before slow source settles");
assert.equal(state.history.data, null, "slow source stays loading without blocking peer state");
assert.equal(state.loading, true, "aggregate loading remains true while one source is pending");
assert.ok(signals.market[0] && signals.cme[0] && signals.latest[0] && signals.calendar[0], "each current request receives an AbortSignal");
assert.ok(signals.fedHistory[0], "archive request receives an AbortSignal");

initialMarket.resolve(fixtures.market("one"));
initialHistory.resolve(fixtures.fedHistory("one"));
state = await settle(runner);
assert.equal(state.history.data.message, "fixture-one");
assert.equal(state.cme.data.marker, "one");
assert.equal(state.fedwatch.history.data[0].snapshot_id, "fed-history-one");

// Hidden pages pause both the interval and visibility refresh; becoming visible
// resumes the lightweight read and leaves the archive untouched.
const beforeHidden = { ...calls };
browser.document.visibilityState = "hidden";
browser.runTimer();
browser.emit("visibilitychange");
await tick();
assert.deepEqual(calls, beforeHidden, "hidden page must not refresh evidence");
browser.document.visibilityState = "visible";
browser.emit("visibilitychange");
runner.flush();
state = await settle(runner);
assert.equal(calls.market, 2);
assert.equal(calls.latest, 2);
assert.equal(calls.cme, 2);
assert.equal(calls.calendar, 2);
assert.equal(calls.fedHistory, 1, "visibility refresh must not reread FedWatch archive");
assert.equal(state.cme.data.marker, "two", "successful module remains available after peer failures");
assert.equal(state.history.data.message, "fixture-one", "failed module retains previous data");
assert.equal(state.fedwatch.data.snapshot_id, "fed-one", "failed latest retains previous data");
assert.equal(state.calendar.data.generated_at, fixtures.calendar("one").generated_at, "failed calendar retains previous data");
assert.ok(state.history.error);
assert.ok(state.fedwatch.error);
assert.ok(state.calendar.error);

// A later visible refresh succeeds without loading the large archive again.
browser.runTimer();
runner.flush();
state = await settle(runner);
assert.equal(calls.market, 3);
assert.equal(calls.fedHistory, 1);
assert.equal(state.cme.data.marker, "three");

// Explicit retry loads all current modules and the archive. Archive failure is
// local: the prior history remains inspectable with an error status.
state.refetch();
runner.flush();
state = await settle(runner);
assert.equal(calls.fedHistory, 2);
assert.equal(state.fedwatch.history.data[0].snapshot_id, "fed-history-one");
assert.ok(state.fedwatch.history.error);
assert.equal(state.cme.data.marker, "four");

state.refetch();
runner.flush();
state = await settle(runner);
assert.equal(calls.fedHistory, 3);
assert.equal(state.fedwatch.history.data[0].snapshot_id, "fed-history-two");
assert.equal(state.cme.data.marker, "five");

// Disable while every request is in flight. Resolving those old promises must
// not repopulate the disabled state after effect cleanup.
state.refetch();
runner.flush();
assert.equal(calls.market, 6);
assert.equal(calls.fedHistory, 4);
runner.render(false);
state = runner.flush();
assert.equal(state.loading, false);
assert.equal(state.history.data, null);
assert.equal(state.fedwatch.data, null);
assert.equal(state.fedwatch.history.data, null);
cancellationMain.forEach(request => request.resolve(fixtures.market("late")));
cancellationHistory.resolve(fixtures.fedHistory("late"));
state = await settle(runner);
assert.equal(state.history.data, null, "cancelled main request must not overwrite disabled state");
assert.equal(state.fedwatch.history.data, null, "cancelled archive request must not overwrite disabled state");
assert.equal(signals.market.at(-1).aborted, true, "disable aborts current market request");
assert.equal(signals.latest.at(-1).aborted, true, "disable aborts latest FedWatch request");
assert.equal(signals.cme.at(-1).aborted, true, "disable aborts CME request");
assert.equal(signals.calendar.at(-1).aborted, true, "disable aborts calendar request");
assert.equal(signals.fedHistory.at(-1).aborted, true, "disable aborts FedWatch archive request");
assert.equal(browser.activeTimerCount(), 0, "disable cleans the lightweight refresh timer");
runner.unmount();
assert.equal(runner.writesAfterUnmount, 0);

// Defer only the archive until the first workspace read settles. Opening that
// gate must not restart the current evidence sources, and normal polling must
// not reopen the archive.
const deferredCalls = { current: 0, archive: 0 };
const delayed = deferred();
const deferredRunner = hookRunner("@/hooks/useWorkbenchEvidence", "useWorkbenchEvidence", {
  "@/adapters/marketMonitor": { async fetchMarketMonitorHistory() { deferredCalls.current++; return fixtures.market("one"); } },
  "@/adapters/cmeOptions": { async fetchCMEOptionsDecision() { deferredCalls.current++; return {}; } },
  "@/adapters/apiClient": { async fetchJson(path) {
    if (path.includes("fedwatch/history")) { deferredCalls.archive++; return delayed.promise; }
    deferredCalls.current++;
    return {};
  } },
}, { window: browser.window, document: browser.document }, new QueryClient());
deferredRunner.render(true, true);
await settle(deferredRunner);
assert.deepEqual(deferredCalls, { current: 4, archive: 0 });
deferredRunner.render(true, false);
await settle(deferredRunner);
assert.deepEqual(deferredCalls, { current: 4, archive: 1 });
delayed.resolve(fixtures.fedHistory("one"));
const ready = await settle(deferredRunner);
assert.equal(ready.fedwatch.history.data[0].snapshot_id, "fed-history-one");
deferredRunner.render(true, false);
await settle(deferredRunner);
assert.equal(deferredCalls.archive, 1, "normal workspace polling cannot reopen the archive");
deferredRunner.unmount();

console.log("Workbench evidence hook: partial failures, retained data, disable cancellation, visibility pause/resume and archive refresh cadence passed; real network calls = 0.");
