import { QueryClient } from "@tanstack/react-query";
import assert from "node:assert/strict";
import { cases, deferred, hookRunner, React, renderToStaticMarkup, tick, loader } from "./strategy-test-harness.mjs";

const view = (marker, status = "fresh") => ({
  snapshot_id: `snapshot-${marker}`,
  as_of: `2026-10-${marker === "old" ? "19" : "25"}T08:00:00Z`,
  source_health: { status },
  next_meeting: { meeting_date: "2026-10-28", expected_rate_pct: 3.75, expected_change_bp: 0, cut_probability: 0, hold_probability: 1, hike_probability: 0, comparisons: { "1d": { expected_rate_delta_bp: 0 }, "1w": { expected_rate_delta_bp: 0 }, "1m": { expected_rate_delta_bp: 0 } }, bins: [{ target_low: 3.5, target_high: 4, probability: 1 }] },
  year_end: null,
  repricing: { direction: "neutral", strength: "weak" },
  factor: { market_implied_path: { meetings: [] } },
});

await cases([
  ["success-to-failure-retains-snapshot", async () => {
    const requests = [];
    const fetchJson = (_url, options) => { const item = { deferred: deferred(), signal: options?.signal }; requests.push(item); return item.deferred.promise; };
    let interval = null;
    const hook = hookRunner("@/hooks/useFedWatch", "useFedWatch", { "@/adapters/apiClient": { fetchJson } }, {
      window: { setInterval(fn) { interval = fn; return 1; }, clearInterval() {} },
    }, new QueryClient());
    hook.render(); hook.flush();
    requests[0].deferred.resolve(view("old")); await tick(); hook.flush();
    assert.equal(hook.render().data.snapshot_id, "snapshot-old");
    interval(); hook.flush();
    assert.equal(hook.render().loading, true);
    requests[1].deferred.reject(new Error("refresh failed")); await tick(); hook.flush();
    const result = hook.render();
    assert.equal(result.error, true);
    assert.equal(result.loading, false);
    assert.equal(result.data.snapshot_id, "snapshot-old");
    assert.equal(result.data.as_of, "2026-10-19T08:00:00Z");
  }],
  ["late-request-cannot-overwrite-new", async () => {
    const requests = [];
    const fetchJson = (_url, options) => { const item = { deferred: deferred(), signal: options?.signal }; requests.push(item); return item.deferred.promise; };
    let interval = null;
    const hook = hookRunner("@/hooks/useFedWatch", "useFedWatch", { "@/adapters/apiClient": { fetchJson } }, {
      window: { setInterval(fn) { interval = fn; return 1; }, clearInterval() {} },
    }, new QueryClient());
    hook.render(); hook.flush();
    requests[0].deferred.resolve(view("old")); await tick(); hook.flush();
    interval(); hook.flush();
    const staleRequest = requests[1];
    interval(); hook.flush();
    assert.equal(staleRequest.signal.aborted, true);
    staleRequest.deferred.resolve(view("stale")); await tick(); hook.flush();
    assert.equal(hook.render().data.snapshot_id, "snapshot-old");
    requests[2].deferred.resolve(view("new")); await tick(); hook.flush();
    assert.equal(hook.render().data.snapshot_id, "snapshot-new");
    assert.equal(hook.render().error, false);
  }],
  ["reload-and-unmount-cancel-old", async () => {
    const requests = [];
    const fetchJson = (_url, options) => { const item = { deferred: deferred(), signal: options?.signal }; requests.push(item); return item.deferred.promise; };
    let intervals = [];
    const hook = hookRunner("@/hooks/useFedWatch", "useFedWatch", { "@/adapters/apiClient": { fetchJson } }, {
      window: { setInterval(fn) { intervals.push(fn); return intervals.length; }, clearInterval() {} },
    }, new QueryClient());
    hook.render(0); hook.flush();
    requests[0].deferred.resolve(view("old")); await tick(); hook.flush();
    intervals[0](); hook.flush();
    hook.render(1); hook.flush();
    assert.equal(requests[1].signal.aborted, true);
    const current = requests[2];
    hook.unmount();
    assert.equal(current.signal.aborted, true);
    current.deferred.resolve(view("late")); await tick();
    assert.equal(hook.writesAfterUnmount, 0);
  }],
  ["loading-and-error-do-not-present-fresh", async () => {
    const mocks = {
      "@/components/shared/FACard": { FACard: ({ children }) => React.createElement("section", {}, children) },
      "@/components/shared/FAStatusPill": { FAStatusPill: ({ children }) => React.createElement("span", {}, children) },
      "@/components/shared/ResearchDetails": { ResearchDetails: ({ children }) => React.createElement("details", {}, children) },
      "@/hooks/useFedWatch": { useFedWatch: () => ({ data: view("old"), loading: true, error: false }) },
      "@/hooks/useMarketMonitor": { useMarketMonitor() { throw new Error("FedWatchContent must render the supplied state without fetching"); } },
    };
    const { FedWatchContent } = loader(mocks)("@/components/market-monitor/FedWatchPanel");
    const loading = renderToStaticMarkup(React.createElement(FedWatchContent, { state: { data: view("old"), loading: true, error: false }, compact: true }));
    assert.match(loading, /正在刷新 · 沿用上次快照/);
    assert.doesNotMatch(loading, />有效</);
    const failed = renderToStaticMarkup(React.createElement(FedWatchContent, { state: { data: view("old"), loading: false, error: true }, compact: true }));
    assert.match(failed, /FedWatch 刷新失败 · 沿用上次快照/);
    assert.match(failed, /2026-10-19/);
    assert.doesNotMatch(failed, />有效</);
  }],
]);
