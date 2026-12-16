import assert from "node:assert/strict";
import { QueryClient } from "@tanstack/react-query";
import { hookRunner, loader, tick } from "./strategy-test-harness.mjs";

const edition = { date: "2026-12-11", run_id: "run-1", as_of: "2026-12-11T00:00:00Z" };
const requests = [];
const api = {
  async fetchJson(path) {
    const url = new URL(path, "https://example.invalid");
    requests.push(url);
    if (url.pathname === "/api/events/flow/overview") {
      return { ...edition, source: "api", status: "unavailable", events: [] };
    }
    return { ...edition, status: "unavailable" };
  },
};
const events = loader({ "@/adapters/apiClient": api, "./apiClient": api })("@/adapters/eventFlow");
const result = await events.fetchEventFlowView(undefined, edition);
assert.equal(result.status, "unavailable");
assert.equal(result.source, "api");
assert.equal(result.has_data, false);
assert.equal(result.brief_summary, null);
for (const key of ["timeline", "table", "chain", "sentiment", "radar", "reports", "report_input_items"]) {
  assert.equal(result[key].length, 0, key);
}

await events.fetchEventFlowEventImpact("gold/1", undefined, edition);
await events.fetchEventFlowMarketReaction("gold/1", undefined, edition);
assert.deepEqual(requests.map(url => url.pathname), [
  "/api/events/flow/overview", "/api/events/report-inputs",
  "/api/events/gold%2F1/impact", "/api/events/gold%2F1/market-reaction",
]);
for (const { searchParams } of requests) {
  for (const [key, value] of Object.entries(edition)) assert.equal(searchParams.get(key), value);
}

// Only the archived list with the same returned cutoff can seed a detail link.
const batch = { date: edition.date, run_id: edition.run_id };
for (const [list, detail, expectedReads] of [
  [batch, edition, 1],
  [undefined, edition, 2],
  [batch, { ...edition, as_of: "2026-12-11T01:00:00Z" }, 2],
  [batch, { ...edition, run_id: "other" }, 2],
]) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
  let reads = 0;
  const runner = hookRunner("@/hooks/useEventFlow", "useEventFlow", {
    "@/adapters/eventFlow": { async fetchEventFlowView() { reads++; return { edition }; } },
  }, {}, client);
  runner.render(true, list); runner.flush(); await tick();
  runner.render(true, detail); runner.flush();
  assert.equal(reads, expectedReads);
  runner.unmount(); client.clear();
}

// A rejected refresh must clear the previous price verdict, not the independent impact.
let reactions = 0;
const evidence = hookRunner("@/hooks/useEventFlowEventEvidence", "useEventFlowEventEvidence", {
  "@/adapters/eventFlow": {
    async fetchEventFlowEventImpact(id) { return { event_id: id, status: "partial" }; },
    async fetchEventFlowMarketReaction(id) {
      reactions++;
      if (reactions === 2) throw new Error("reaction 503");
      return { event_id: reactions === 1 ? id : "wrong", pricing_status: "priced" };
    },
  },
});
const readEvidence = () => { evidence.render("event-a", edition); return evidence.flush(); };
readEvidence(); await tick();
assert.equal(readEvidence().marketReaction.pricing_status, "priced");
readEvidence().refetch();
assert.equal(readEvidence().marketReaction, null);
await tick();
const failure = readEvidence();
assert.equal(failure.marketReaction, null);
assert.equal(failure.marketReactionError.message, "reaction 503");
assert.equal(failure.impactIdentity, "verified");
assert.equal(failure.impact.status, "partial");
failure.refetch(); await tick();
const mismatch = readEvidence();
assert.equal(mismatch.marketReactionIdentity, "mismatch");
assert.equal(mismatch.marketReaction, null);
evidence.render(null, edition); evidence.flush().refetch();
assert.equal(reactions, 3);
evidence.unmount();
