import assert from "node:assert/strict";
import dagre from "dagre";
import { QueryClient } from "@tanstack/react-query";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import ts from "typescript";
import { deferred, hookRunner, loader, React, renderToStaticMarkup, tick } from "./strategy-test-harness.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const sourcePath = join(__dirname, "../src/adapters/pipeline-dag-groups.ts");
const source = readFileSync(sourcePath, "utf8");

const transpiled = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.CommonJS,
    target: ts.ScriptTarget.ES2022,
    esModuleInterop: true,
  },
}).outputText;

const module = { exports: {} };
vm.runInNewContext(transpiled, {
  exports: module.exports,
  module,
  console,
}, { filename: sourcePath });

const {
  DAG_GROUPS,
  DAG_TASK_DATA_FLOW_EDGES,
  buildFixedTaskDataFlowEdges,
} = module.exports;

const requiredTasksByGroup = {
  feature_processing: {
    oil_geopolitical_feature: "石油地缘",
    source_health_check: "数据健康门控",
    mainline_attribution: "主线归因",
    transmission_chain_detection: "传导链识别",
    market_validation: "市场验证",
  },
  analysis_agents: {
    gold_mainline_agent: "黄金主线 Agent",
  },
  decision_synthesis: {
    driver_decomposition: "驱动拆解",
    gold_macro_overview: "黄金总览模型",
    verification_matrix: "待验证矩阵",
    review_gate: "ReviewGate",
  },
  final_presentation: {
    gold_mainlines_page: "黄金主线页",
    oil_geopolitics_page: "石油地缘页",
    processing_monitor: "加工监控",
  },
};

const requiredContractFields = [
  "mainlines",
  "primary_mainline",
  "transmission_chains",
  "bullish_drivers",
  "bearish_drivers",
  "dominant_driver",
  "verification_needed",
  "theme_rankings",
  "gold_phase",
  "war_oil_rate_chain",
  "source_health",
  "p0_missing",
  "p1_missing",
  "p2_missing",
  "mainline_impact",
  "can_build_gold_macro_overview",
  "processing_trace_id",
];

const requiredEdges = [
  ["event_flow_feature", "source_health_check"],
  ["real_rate_feature", "source_health_check"],
  ["technical_feature", "source_health_check"],
  ["option_wall", "source_health_check"],
  ["positioning_feature", "source_health_check"],
  ["oil_geopolitical_feature", "source_health_check"],
  ["source_health_check", "mainline_attribution"],
  ["event_flow_feature", "mainline_attribution"],
  ["real_rate_feature", "mainline_attribution"],
  ["technical_feature", "mainline_attribution"],
  ["option_wall", "mainline_attribution"],
  ["positioning_feature", "mainline_attribution"],
  ["jin10_flash_parse", "oil_geopolitical_feature"],
  ["market_candle_parse", "oil_geopolitical_feature"],
  ["oil_geopolitical_feature", "transmission_chain_detection"],
  ["mainline_attribution", "transmission_chain_detection"],
  ["transmission_chain_detection", "gold_mainline_agent"],
  ["source_health_check", "gold_mainline_agent"],
  ["gold_mainline_agent", "coordinator"],
  ["coordinator", "driver_decomposition"],
  ["driver_decomposition", "gold_macro_overview"],
  ["source_health_check", "gold_macro_overview"],
  ["source_health_check", "review_gate"],
  ["gold_macro_overview", "verification_matrix"],
  ["gold_macro_overview", "review_gate"],
  ["review_gate", "final_report_json"],
  ["gold_macro_overview", "dashboard"],
  ["gold_macro_overview", "gold_mainlines_page"],
  ["gold_macro_overview", "oil_geopolitics_page"],
  ["source_health_check", "processing_monitor"],
  ["verification_matrix", "processing_monitor"],
  ["mainline_attribution", "source_trace"],
];

function assertContractFields(actual, message) {
  assert.equal(JSON.stringify(actual), JSON.stringify(requiredContractFields), message);
}

for (const [groupId, tasks] of Object.entries(requiredTasksByGroup)) {
  const groupTasks = new Map(DAG_GROUPS[groupId].tasks.map((task) => [task.id, task.label]));
  for (const [taskId, label] of Object.entries(tasks)) {
    assert.equal(groupTasks.get(taskId), label, `${groupId} missing task ${taskId}`);
  }
}

for (const [from, to] of requiredEdges) {
  const edge = DAG_TASK_DATA_FLOW_EDGES.find((item) => item.from === from && item.to === to);
  assert.ok(edge, `missing edge ${from} -> ${to}`);
  const fields = edge.data_contract?.fields ?? [];
  assertContractFields(
    fields,
    `edge ${from} -> ${to} must declare the Gold v3 data contract fields`,
  );
}

const allNodes = Object.values(DAG_GROUPS).flatMap((group) =>
  group.tasks.map((task) => ({
    node_id: task.id,
    type: group.type,
    label: task.label,
    sub_type: group.label,
    trade_date: null,
    status: "pending",
    category: group.id,
    module: group.module,
    input: { source: "test", summary: "", fields: {}, source_refs: [], artifact_refs: [] },
    output: { source: "test", summary: "", fields: {}, source_refs: [], artifact_refs: [] },
    execution: { started_at: null, ended_at: null, duration_ms: null, retries: 0 },
    upstream_ids: [],
    downstream_ids: [],
  })),
);

const builtEdges = buildFixedTaskDataFlowEdges(allNodes);
for (const [from, to] of requiredEdges) {
  const edge = builtEdges.find((item) => item.from === from && item.to === to);
  assert.ok(edge, `built DAG missing edge ${from} -> ${to}`);
  assertContractFields(
    edge.data_contract.fields,
    `built edge ${from} -> ${to} must preserve the Gold v3 data contract fields`,
  );
}

console.log("Gold v3 pipeline DAG contract OK");

// A business date can fall beyond the first page of the unfiltered run list.
const dayPages = [];
const { fetchSchedulerTradeDay } = loader({
  "@/adapters/apiClient": { async fetchJson(path, { signal }) {
    assert.ok(signal instanceof AbortSignal);
    const query = new URL(path, "http://localhost").searchParams;
    assert.equal(query.get("trade_date"), "2026-12-10");
    const offset = Number(query.get("offset"));
    dayPages.push(offset);
    return { filtered_total: 101, task_runs: Array.from({ length: offset ? 1 : 100 }, (_, i) => ({ run_id: String(offset + i) })) };
  } },
})("@/adapters/scheduler");
const dayRuns = await fetchSchedulerTradeDay(30, "2026-12-10", new AbortController().signal);
assert.deepEqual(dayPages, [0, 100]);
assert.equal(dayRuns.length, 101);
assert.equal(dayRuns.at(-1).run_id, "100");

// Drive the same task reader as the launch and re-query actions, with a virtual clock.
function taskReader(read) {
  const taskId = "test-premarket-id";
  const updates = [], notices = [], requests = [], timers = new Map();
  const controller = new AbortController();
  const { pollPremarketTask } = loader({
    "@/adapters/apiClient": { fetchJson: async (path, init) => {
      assert.equal(path, `/api/tasks/${taskId}`);
      assert.equal(init.method ?? "GET", "GET");
      requests.push(init);
      return read(taskId, requests.length);
    } },
  }, {
    setTimeout(fn) { timers.set(fn, fn); return fn; },
    clearTimeout(id) { timers.delete(id); },
  })("@/adapters/scheduler");
  function start() {
    pollPremarketTask(taskId, controller.signal,
      (status, terminal) => updates.push([status, terminal]), reason => notices.push(reason));
  }
  async function advance() {
    await tick();
    const next = timers.keys().next().value;
    if (next) { timers.delete(next); next(); }
    await tick();
  }
  start();
  return { updates, notices, requests, timers, controller, start, advance };
}

for (const status of ["success", "failed", "partial_success", "cancelled", "stale", "blocked", "degraded", "timeout"]) {
  const reader = taskReader(id => ({ id, status }));
  await reader.advance();
  assert.deepEqual(reader.updates, [[status, true]]);
  assert.equal(reader.timers.size, 0);
}

const exhausted = taskReader((id, attempt) => ({ id, status: attempt <= 30 ? "running" : "partial_success" }));
for (let i = 0; i < 30; i++) await exhausted.advance();
assert.equal(exhausted.requests.length, 30);
assert.equal(exhausted.notices.length, 1);
assert.equal(exhausted.timers.size, 0);
exhausted.start();
await exhausted.advance();
assert.deepEqual(exhausted.updates.at(-1), ["partial_success", true]);

const errors = taskReader((id, n) => {
  if (n === 3) return { id, status: "pending" };
  throw new Error("read unavailable");
});
for (let i = 0; i < 6; i++) await errors.advance();
assert.equal(errors.requests.length, 6);
assert.equal(errors.notices.length, 1);
assert.equal(errors.timers.size, 0);

const waiting = taskReader(id => ({ id, status: "running" }));
await tick();
waiting.controller.abort();
assert.equal(waiting.timers.size, 0);

const late = deferred();
const reading = taskReader(() => late.promise);
reading.controller.abort();
assert.equal(reading.requests[0].signal.aborted, true);
late.resolve({ id: "test-premarket-id", status: "failed" });
await reading.advance();
assert.deepEqual([reading.updates, reading.notices], [[], []]);
console.log("Premarket terminal states, polling limits, recovery and cancellation passed");

const launches = [], watches = [];
const taskId = "fixture-launched-id";
let launchAllowed = true;
const api = { fetchJson: async (path, init) => {
  if (path === "/api/tasks/premarket/preflight") {
    assert.ok(init.signal instanceof AbortSignal);
    return { can_launch: launchAllowed, blocking_reasons: launchAllowed ? [] : ["legacy_active_task"], stale_legacy_task_ids: [] };
  }
  assert.equal(path, "/api/tasks/premarket");
  launches.push(init.method);
  return { task_id: taskId };
} };
const scheduler = loader({ "@/adapters/apiClient": api })("@/adapters/scheduler");
const DashboardLink = ({ to, children }) => React.createElement("a", { href: to }, children);
const page = hookRunner("@/pages/PipelineDagPage", "PipelineDagPage", {
  "@/adapters/apiClient": api,
  "@/adapters/scheduler": {
    ...scheduler,
    fetchAgentAnalysis: async () => [],
    fetchSchedulerOverview: async () => ({ task_runs: [] }),
    pollPremarketTask(id, signal, update, pause) { watches.push({ id, signal, update, pause }); },
  },
  "@/adapters/pipeline-dag": {
    fetchJobDagIndex: async jobName => ({ topology: { jobName, ops: [] }, runs: [] }),
    STAGE_ORDER: [],
  },
  "@/adapters/dagster": { buildDagsterDagGraph: () => ({ nodes: [], edges: [] }) },
  "@/hooks/useNodeDetail": { useNodeDetail: () => ({ detail: null, isLoading: false }) },
  "@xyflow/react": {
    ReactFlowProvider: React.Fragment, Panel: "div",
    useNodesState: () => [[], () => {}], useEdgesState: () => [[], () => {}],
  },
  "react-router-dom": { Link: DashboardLink, useSearchParams: () => [new URLSearchParams(), () => {}] },
}, {}, new QueryClient());
function controls() {
  const elements = React.Children.toArray(page.flush().props.children.props.children);
  const bar = elements.find(el => typeof el.props.onRun === "function");
  const status = elements.find(el => el.props.role === "status");
  const markup = renderToStaticMarkup(bar);
  assert.ok(markup.includes('href="/scheduler"') && markup.includes("全景画布"));
  return { bar: bar.props, status: status?.props.children, markup };
}
page.render();
page.flush();
await tick();
await controls().bar.onRun();
const firstWatch = watches.at(-1);
assert.equal(firstWatch.id, taskId);
firstWatch.pause("连续读取失败");
assert.match(controls().markup, /重新查询状态/);
assert.match(controls().status, /状态待确认.*fixture-launched-id/);
await controls().bar.onRun();
assert.deepEqual(launches, ["POST"]);
assert.equal(watches.length, 2);
assert.equal(watches.at(-1).id, taskId);
assert.ok(firstWatch.signal.aborted);
for (const status of ["partial_success", "failed", "cancelled", "stale", "blocked", "degraded", "success", "timeout"]) {
  if (status !== "partial_success") await controls().bar.onRun();
  assert.equal(controls().bar.running, true);
  watches.at(-1).update(status, true);
  const settled = controls();
  assert.ok(settled.status.includes(taskId) && settled.status.includes(status));
  assert.equal(settled.bar.running, false);
  assert.equal(settled.bar.canRunPipeline, true);
  assert.match(settled.markup, /执行运行/);
  await tick();
}
const previousLaunchCount = launches.length;
launchAllowed = false;
await controls().bar.onRun();
assert.equal(launches.length, previousLaunchCount, "cached permission cannot bypass a fresh blocked preflight");
assert.equal(controls().bar.canRunPipeline, false);
page.unmount();
assert.ok(watches.at(-1).signal.aborted);
console.log("Premarket page restores the launch action and rechecks the original task ID");

const requests = [];
const indexSignal = new AbortController().signal;
let runError = false;
const readJob = loader({
  "@/adapters/apiClient": { fetchJson: async (_, init) => {
    assert.equal(init.signal, indexSignal);
    const { query, variables } = JSON.parse(init.body);
    requests.push(variables.jobName);
    if (query.includes("RunsQuery")) return { data: { runsOrError: runError ? { message: "runtime unavailable" } : { results: [] } } };
    return { data: { pipelineOrError: { name: variables.jobName, solids: [{
      name: "gold_perp_capture", definition: { description: null }, inputs: [], outputs: [],
    }] } } };
  } },
});
const { fetchJobDagIndex } = readJob("@/adapters/pipeline-dag");
const { buildDagsterDagGraph } = readJob("@/adapters/dagster");
for (const job of ["premarket_job", "gold_perp_ingestion_job", "premarket_job"]) {
  const { topology, runs } = await fetchJobDagIndex(job, indexSignal);
  assert.deepEqual(requests.splice(0), [job, job]);
  assert.equal(topology.jobName, job);
  if (job === "gold_perp_ingestion_job") {
    const graph = buildDagsterDagGraph(topology, runs, null);
    assert.deepEqual(Array.from(graph.nodes, node => node.node_id), ["gold_perp_capture"]);
    assert.equal(graph.edges.length, 0);
  }
}
runError = true;
await assert.rejects(fetchJobDagIndex("gold_perp_ingestion_job", indexSignal), /runtime unavailable/);
console.log("Dagster scoped history, capture topology and errors passed");

const logicalNodeId = "macro_collect";
const latestNode = deferred(), nodeRequests = [], runReads = [];
const legacyRunReads = [];
const sameDayRuns = ["new", "old", "no-events"].map(runId => ({
  runId, jobName: "premarket_job", tradeDate: "2026-06-18", tags: {}, status: "success",
}));
const nodeFixture = {
  ...allNodes[0], node_id: logicalNodeId,
  input: { ...allNodes[0].input, fields: { matched_ops: ["macro_collect_op"] } },
};
const date = sameDayRuns[0].tradeDate;
const legacyTasks = ["current-list-run", "old-list-run", "unfinished-run", "skipped-run"].map((run_id, index) => ({
  run_id, task_type: "macro_collect", task_name: "macro_collect", trade_date: date,
  started_at: `${date}T0${8 - index}:00:00Z`, status: index === 0 ? "success" : "failed",
}));
const { fetchRunDetail } = loader({
  "@/adapters/apiClient": { async fetchJson(path) {
    legacyRunReads.push(path);
    const run_id = path.split("/").at(-1).split("?")[0];
    if (run_id === "unfinished-run" || run_id === "skipped-run") {
      return {
        run_id, status: "failed",
        steps: [{ step_id: "step-a", task_name: "macro_collect", status: "queued",
          execution_status: run_id === "unfinished-run" ? "unknown" : "skipped" }],
      };
    }
    if (run_id !== "old-list-run") return { run_id, steps: [] };
    return {
      run_id, status: "failed",
      steps: [
        { step_id: "step-1", task_name: "macro_collect", status: "failed", error_message: "上游响应超时", ended_at: `${date}T07:01:00Z` },
        { step_id: "step-2", task_name: "macro_collect", status: "failed", error_message: "没有独立事件的步骤", ended_at: `${date}T07:02:00Z` },
      ],
      events: [
        { run_id, task_id: "step-1", event_type: "STEP_FAILURE", payload: { error_message: "上游响应超时" } },
        { run_id, task_id: "unrelated", event_type: "STEP_FAILURE", payload: { step_name: "other_op" } },
        { run_id: "another-run", task_id: "step-1", event_type: "STEP_FAILURE", payload: { error_message: "其他运行" } },
      ],
    };
  } },
})("@/adapters/scheduler");
const historyPage = hookRunner("@/pages/PipelineDagPage", "PipelineDagPage", {
  dagre: { default: dagre },
  "@/adapters/apiClient": { fetchJson: async () => ({ can_launch: true, blocking_reasons: [], stale_legacy_task_ids: [] }) },
  "@/adapters/scheduler": {
    fetchSchedulerOverview: async () => ({ task_runs: legacyTasks }), fetchAgentAnalysis: async () => [],
    fetchRunDetail,
    fetchSchedulerNodeDetail: async id => { nodeRequests.push(id); return latestNode.promise; },
  },
  "@/adapters/pipeline-dag": {
    fetchJobDagIndex: async jobName => ({ topology: { jobName, ops: [] }, runs: sameDayRuns }),
    STAGE_ORDER: [],
  },
  "@/adapters/dagster": {
    async fetchDagsterRunDetail(runId) {
      runReads.push(runId);
      const stepEvents = runId === "no-events" ? [] : [
        { stepKey: "other_op", eventType: "STEP_SUCCESS" },
        { stepKey: "macro_collect_op", eventType: runId === "old" ? "STEP_FAILURE" : "STEP_SUCCESS" },
      ];
      return { runId, jobName: "premarket_job", stepEvents };
    },
    buildDagsterDagGraph(_topology, runs) {
      return { nodes: [{ ...nodeFixture, status: runs[0]?.runId === "old" ? "failed" : "success" }], edges: [] };
    },
  },
  "@xyflow/react": {
    ReactFlowProvider: React.Fragment, Panel: "div",
    useNodesState: () => [[{ id: logicalNodeId, data: { node_spec: nodeFixture } }], () => {}],
    useEdgesState: () => [[], () => {}],
  },
  "react-router-dom": { Link: DashboardLink, useSearchParams: () => [new URLSearchParams({ focus: logicalNodeId }), () => {}] },
}, { window: { setTimeout: () => 1, clearTimeout() {} } }, new QueryClient());
async function historyControls() {
  for (let i = 0; i < 3; i++) { historyPage.render(); historyPage.flush(); await tick(); }
  const contents = React.Children.toArray(historyPage.flush().props.children.props.children);
  const workspace = React.Children.toArray(contents.at(-1).props.children);
  return {
    bar: contents.find(el => el.props.onRunChange).props,
    panel: workspace.find(el => el.props.onCloseNode).props,
    canvas: React.Children.toArray(workspace[0].props.children)
      .flatMap(el => React.Children.toArray(el.props.children)).find(el => el.props?.rfNodes)?.props,
  };
}
let historyView = await historyControls();
assert.deepEqual(nodeRequests, [logicalNodeId]);
historyView.bar.onRunChange("old");
historyView = await historyControls();
latestNode.resolve({ name: "latest-only", run_id: "new", task_type: "latest-only", status: "success", events: [], steps: [] });
historyView = await historyControls();
assert.equal(historyView.panel.node.status, "failed");
assert.notEqual(historyView.panel.node.label, "latest-only");
assert.deepEqual(Array.from(historyView.panel.historyEvents, event => event.eventType), ["STEP_FAILURE"]);
historyView.bar.onRunChange("no-events");
historyView = await historyControls();
assert.equal(historyView.panel.historyEvents.length, 0);
historyView.panel.onSelectRun("old-list-run");
historyView = await historyControls();
assert.ok(legacyRunReads.includes("/api/runs/old-list-run?view=ads"));
assert.equal(historyView.panel.selectedRunId, "old-list-run");
assert.equal(historyView.panel.node.status, "failed");
assert.deepEqual(Array.from(historyView.panel.historyEvents, event => [event.stepKey, event.eventType, event.message]), [
  ["macro_collect", "STEP_FAILURE", "上游响应超时"],
  ["macro_collect", "status_changed", "没有独立事件的步骤"],
]);
for (const [runId, status] of [["unfinished-run", "unknown"], ["skipped-run", "skipped"]]) {
  historyView.panel.onSelectRun(runId);
  historyView = await historyControls();
  assert.equal(historyView.panel.node.status, status);
  assert.equal(historyView.panel.historyEvents[0].status, status);
  assert.equal(historyView.canvas.rfNodes[0].data.node_spec.status, status);
  assert.equal(historyView.canvas.rfNodes[0].data.node_spec.execution.duration_ms, null);
  assert.equal(historyView.bar.summary.success, 0);
}
assert.deepEqual(nodeRequests, [logicalNodeId], "historical nodes never request the latest binding");
assert.deepEqual(runReads, ["new", "old", "no-events"]);
historyPage.unmount();
console.log("Historical run switches isolate matching step events, late latest bindings and absent node data");
