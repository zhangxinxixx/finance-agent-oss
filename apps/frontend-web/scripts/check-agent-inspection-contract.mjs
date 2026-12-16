import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { loader } from "./strategy-test-harness.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));

function source(relativePath) {
  return readFileSync(join(__dirname, "..", relativePath), "utf8");
}

const panels = source("src/components/agent-tasks/AgentTaskPanels.tsx");
const adapter = source("src/adapters/agentTasks.ts");
const removedPanelPath = join(__dirname, "..", "src/components/agent-tasks/AgentInspectionPanel.tsx");

assert.equal(existsSync(removedPanelPath), false, "raw agent inspection panel must not remain reachable");
assert.doesNotMatch(panels, /AgentTaskIOPanels|TracePanel|LogPanel|EventTimelinePanel/, "task detail must stay on ADS summaries and reviews");
assert.doesNotMatch(adapter, /\/artifacts`|\/logs`|\/events`|\/steps`/, "task adapter must not request lower-layer detail endpoints");
assert.match(adapter, /\?view=ads/, "task detail requests must explicitly select the ADS view");

const runId = " requested run ";
const date = "2026-10-14";
const run = {
  run_id: runId, trading_date: date, status: "failed", snapshot_id: "snapshot",
  qualification: { run_status: "failed" },
  steps: [{ step_id: "legacy", task_name: "strategy_card", status: "queued", execution_status: "unknown", progress: 0 }],
};
let inspection;
let reviewFailure;
const requests = [];
const { fetchAgentTasksView } = loader({
  "@/adapters/apiClient": {
    async fetchJson(path) {
      const url = new URL(path, "https://test.invalid");
      assert.notEqual(url.pathname, "/api/runs", "a deep link reads its run regardless of the latest list");
      if (url.pathname === "/api/reviews") {
        if (reviewFailure) throw reviewFailure;
        return { reviews: [], total: 0 };
      }
      if (url.pathname === `/api/runs/${encodeURIComponent(runId)}`) return run;
      assert.equal(url.pathname, "/api/agent-analysis/inspect");
      requests.push(url);
      assert.equal(url.searchParams.get("run_id"), runId);
      assert.equal(url.searchParams.get("date"), date);
      assert.equal(url.searchParams.get("view"), "ads");
      if (inspection instanceof Error) throw inspection;
      return inspection;
    },
  },
})("@/adapters/agentTasks");

for (const agents of [[], [{ agent_name: "macro", run_id: runId }]]) {
  inspection = { agents, run_id: runId };
  const count = requests.length;
  const result = await fetchAgentTasksView(runId);
  assert.equal(result.agent_inspection, inspection);
  assert.equal(result.detail_error, null);
  assert.equal(result.selected_run.qualification.run_status, "failed");
  assert.equal(result.selected_run.steps[0].execution_status, "unknown");
  assert.equal(result.selected_run.steps[0].progress, null);
  assert.equal(requests.length, count + 1, "one scoped request even when no record exists");
}

for (const bad of [{ agents: [], run_id: "latest" }, { run_id: runId, agents: [{ run_id: "latest" }] }, new Error("inspection HTTP 503")]) {
  inspection = bad;
  const result = await fetchAgentTasksView(runId);
  assert.equal(result.selected_run.run_id, runId);
  assert.equal(result.agent_inspection, null);
  assert.match(result.detail_error, bad instanceof Error ? /HTTP 503/ : /运行标识/);
}
reviewFailure = new Error("reviews HTTP 503");
await assert.rejects(fetchAgentTasksView(runId), /reviews HTTP 503/);
const page = source("src/pages/AgentTaskDetailPage.tsx");
assert.match(page, /本次运行没有巡检记录/);
assert.match(page, /巡检读取失败/);
assert.doesNotMatch(page, /agent\.(input|output|prompt)\b/);

console.log("Agent inspection contract OK (historical run, empty, mismatched identity and read failures)");
