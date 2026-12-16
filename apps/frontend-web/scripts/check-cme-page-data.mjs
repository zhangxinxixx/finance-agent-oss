import assert from "node:assert/strict";
import { cmeFixture } from "./cme-options-test-fixtures.mjs";
import { QueryClient } from "@tanstack/react-query";
import { deferred, hookRunner, loader, tick } from "./strategy-test-harness.mjs";

function setup() {
  const client = new QueryClient();
  const requests = [], observationRequests = [], intervals = new Map(), focus = new Map(), visibility = new Map();
  let nextTimer = 0, snapshotRefreshes = 0, decisionRefreshes = 0;
  const snapshotCalls = [], decisionCalls = [];
  const snapshotRefetch = () => { snapshotRefreshes++; };
  const decisionRefetch = () => { decisionRefreshes++; };
  const document = { visibilityState: "visible",
    addEventListener: (name, fn) => visibility.set(name, fn),
    removeEventListener: (name, fn) => { assert.equal(visibility.get(name), fn); visibility.delete(name); },
  };
  const runner = hookRunner("@/hooks/useCMEOptionsPageData", "useCMEOptionsPageData", {
    "@/adapters/cmeOptions": { fetchCMEOptionsDates: (source, { signal }) => {
      assert.ok(["research", "observation"].includes(source));
      const request = { ...deferred(), signal };
      (source === "research" ? requests : observationRequests).push(request); return request.promise;
    } },
    "@/hooks/useCMEOptions": { useCMEOptions: (date, enabled) => {
      snapshotCalls.push({ date, enabled }); return { data: null, refetch: snapshotRefetch };
    } },
    "@/hooks/useCMEOptionsDecision": { useCMEOptionsDecision: (date, enabled) => {
      decisionCalls.push({ date, enabled }); return { data: null, refetch: decisionRefetch };
    } },
  }, { document, window: {
    setInterval: (fn, ms) => { assert.equal(ms, 300_000); intervals.set(++nextTimer, fn); return nextTimer; },
    clearInterval: (id) => intervals.delete(id),
    addEventListener: (name, fn) => focus.set(name, fn),
    removeEventListener: (name, fn) => { assert.equal(focus.get(name), fn); focus.delete(name); },
  } }, client);
  runner.render(); runner.flush();
  return { runner, requests, observationRequests, intervals, focus, visibility, document, snapshotCalls, decisionCalls,
    refreshCounts: () => [snapshotRefreshes, decisionRefreshes], timerCount: () => nextTimer };
}

{
  const test = setup(), { runner, requests } = test;
  assert.equal(test.snapshotCalls.at(-1).enabled, true, "snapshot reads start in parallel without waiting for slow date discovery");
  assert.equal(test.decisionCalls.at(-1).enabled, true, "decision reads start in parallel without waiting for slow date discovery");
  requests[0].resolve(["2026-10-22", "2026-10-21"]); await tick();
  let state = runner.flush();
  assert.equal(state.isDatesLoading, false);
  assert.equal(test.snapshotCalls.at(-1).enabled, true);
  assert.equal(test.decisionCalls.at(-1).enabled, true);
  assert.equal(test.timerCount(), 1, "rerenders must not reset the refresh interval");

  const acceptedDates = state.availableDates;
  state.refreshCME(); runner.flush();
  requests[1].reject(new Error("date refresh failed")); await tick();
  state = runner.flush();
  assert.match(state.datesError, /研究报告.*date refresh failed.*上次目录/);
  assert.equal(state.availableDates, acceptedDates, "failed refresh retains the previous date list");
  assert.deepEqual(test.refreshCounts(), [1, 1]);

  state.refreshCME(); runner.flush();
  state.refreshCME(); runner.flush();
  requests[3].resolve(["2026-10-23"]); await tick();
  state = runner.flush();
  requests[2].reject(new Error("obsolete failure")); await tick();
  state = runner.flush();
  assert.deepEqual(Array.from(state.availableDates), ["2026-10-23"]);
  assert.equal(state.datesError, null, "obsolete errors cannot overwrite a successful retry");

  runner.render("2026-10-21"); state = runner.flush();
  assert.equal(test.intervals.size, 0);
  assert.equal(test.focus.size, 0);
  assert.equal(test.visibility.size, 0);
  assert.equal(test.snapshotCalls.at(-1).date, "2026-10-21");
  assert.equal(test.decisionCalls.at(-1).date, "2026-10-21");
  state.refreshCME(); runner.flush();
  requests[4].resolve(["2026-10-24"]); await tick();
  state = runner.flush();
  assert.equal(state.selectedDate, "2026-10-21", "refresh cannot move a pinned historical date");

  runner.render(undefined); state = runner.flush();
  assert.equal(test.intervals.size, 1);
  test.document.visibilityState = "hidden";
  test.focus.get("focus")();
  assert.equal(requests.length, 5);
  test.document.visibilityState = "visible";
  test.visibility.get("visibilitychange")(); runner.flush();
  assert.equal(requests.length, 6);
  runner.unmount();
  requests[5].resolve(["2026-10-25"]); await tick();
  assert.equal(runner.writesAfterUnmount, 0);
  assert.equal(test.intervals.size + test.focus.size + test.visibility.size, 0);
}

{
  const { runner, requests, observationRequests, snapshotCalls, decisionCalls } = setup();
  observationRequests[0].reject(Object.assign(new Error("missing endpoint"), {status: 404}));
  requests[0].reject(new Error("initial dates unavailable")); await tick();
  const state = runner.flush();
  assert.equal(state.isDatesLoading, false);
  assert.match(state.datesError, /研究报告.*initial dates unavailable/);
  assert.match(state.datesError, /公告观测.*missing endpoint/);
  assert.equal(snapshotCalls.at(-1).enabled, true, "date-list failure must not prevent latest snapshot reads");
  assert.equal(decisionCalls.at(-1).enabled, true);
  runner.unmount();
}

{
  const { runner, requests } = setup();
  const state = runner.flush();
  state.refreshCME(); runner.flush();
  requests[1].resolve(["2026-10-23"]); await tick();
  runner.flush();
  requests[0].resolve(["2026-10-20"]); await tick();
  const latest = runner.flush();
  assert.equal(latest.isDatesLoading, false, "an initial request superseded by refresh cannot leave loading stuck");
  assert.deepEqual(Array.from(latest.availableDates), ["2026-10-23"]);
  runner.unmount();
}

{
  const { runner, requests, observationRequests } = setup();
  observationRequests[0].resolve(["2026-11-25", "2026-11-24"]); await tick();
  let state = runner.flush();
  assert.deepEqual(Array.from(state.availableDates), ["2026-11-25", "2026-11-24"]);
  assert.equal(state.isDatesLoading, false);
  assert.equal(state.datesPending, "研究报告");
  runner.render("2026-11-24"); runner.flush();
  requests[0].resolve(["2026-11-26", "2026-11-25"]); await tick(); state = runner.flush();
  assert.deepEqual(Array.from(state.availableDates), ["2026-11-26", "2026-11-25", "2026-11-24"]);
  assert.equal(state.selectedDate, "2026-11-24"); assert.equal(state.datesPending, null);
  state.refreshCME(); runner.flush();
  observationRequests[1].reject(Object.assign(new Error("source changed"), {status: 409}));
  requests[1].resolve(["2026-11-26"]); await tick(); state = runner.flush();
  assert.deepEqual(Array.from(state.availableDates), ["2026-11-26"], "rejected catalog cannot lend old dates");
  assert.equal(state.selectedDate, "2026-11-24"); assert.match(state.datesError, /公告观测.*source changed/);
  runner.unmount();
}
{
  const { runner, requests, observationRequests } = setup();
  requests[0].resolve(["2026-11-13"]); await tick();
  assert.equal(runner.flush().datesPending, "公告观测");
  observationRequests[0].reject(Object.assign(new Error("404"), {status: 404})); await tick();
  const state = runner.flush();
  assert.deepEqual(Array.from(state.availableDates), ["2026-11-13"]);
  assert.match(state.datesError, /公告观测.*404/); assert.equal(state.datesPending, null);
  runner.unmount();
}

{
  const calls = [];
  let payload = { dates: ["2024-02-29", "2024-02-29", "2024-02-28"] };
  const { fetchCMEOptionsDates } = loader({ "@/adapters/apiClient": {
    fetchJson: async url => { calls.push(url); return payload; },
  } })("@/adapters/cmeOptions");
  assert.deepEqual(Array.from(await fetchCMEOptionsDates("observation")), ["2024-02-29", "2024-02-28"]);
  await fetchCMEOptionsDates();
  assert.deepEqual(calls, ["/api/options/observation-dates", "/api/options/dates"]);
  for (payload of [{dates:["2025-02-29"]}, {}, {dates:[null]}]) {
    await assert.rejects(fetchCMEOptionsDates("observation"), /交易日目录格式无效/);
  }
}

{
  const source = (date, id) => ({ ...cmeFixture(true, date), trade_date: date, snapshot_id: id, has_data: true });
  const day = "2026-11-25", previous = "2026-11-24";
  let observation = source(previous, "wrong-observation"), research = source(previous, "wrong-research");
  const { fetchCMEOptionsData } = loader({ "@/adapters/apiClient": {
    fetchJson: async url => url.includes("/observations") ? observation : research,
  } })("@/adapters/cmeOptions");
  assert.equal((await fetchCMEOptionsData(day, true)).source, "unavailable");
  research = source(day, "matching-research");
  assert.equal((await fetchCMEOptionsData(day, true)).snapshot_id, "matching-research");
  research = source(previous, "wrong-research"); observation = source(day, "matching-observation");
  assert.equal((await fetchCMEOptionsData(day, true)).snapshot_id, "matching-observation");
  observation = { ...source(day, "registered-observation"), observation_only: true };
  research = { ...source(day, "legacy-observation"), observation_only: true };
  assert.equal((await fetchCMEOptionsData(day, true)).snapshot_id, "registered-observation");
  research = source(day, "published-research");
  assert.equal((await fetchCMEOptionsData(day, true)).snapshot_id, "published-research");
}
console.log("CME page data: read gating, failure retention/retry, stale response isolation, pinned dates, visibility cadence and unmount cleanup passed; network calls = 0.");
