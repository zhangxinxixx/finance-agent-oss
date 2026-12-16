import assert from "node:assert/strict";
import { QueryClient } from "@tanstack/react-query";
import { StaticRouter } from "react-router-dom";
import { deferred, hookRunner, loader, React, renderToStaticMarkup, tick } from "./strategy-test-harness.mjs";

async function renderOverview(response, dagsterRuns = [], pageOptions) {
  const api = { fetchJson: async (_, init) => {
    assert.ok(init.signal instanceof AbortSignal);
    if (!response) throw new Error("overview offline");
    return response;
  }};
  const runner = hookRunner("@/hooks/useScheduler", "useSchedulerOverview", {
    "@/adapters/apiClient": api,
    "@/adapters/dagster": { fetchDagsterRuns: async job => dagsterRuns.filter(run => run.jobName === job), fetchDagsterSchedules: async () => [] },
  }, {}, new QueryClient());
  runner.render(7, pageOptions);
  runner.flush();
  await tick();
  const state = runner.flush();
  assert.ok(state.data);
  runner.unmount();
  const load = loader({ "@/adapters/apiClient": api, "@/hooks/useScheduler": { useSchedulerOverview: () => state } });
  function render(page) {
    return renderToStaticMarkup(React.createElement(StaticRouter, { location: "/scheduler/grid" },
      React.createElement(load("@/pages/" + page).default)));
  }
  return { data: state.data, grid: render("SchedulerCenterPage"), list: render("TaskScheduleListPage") };
}

const partial = await renderOverview(null);
assert.equal(partial.data.partial_reason, "overview offline");
assert.equal(partial.data.data_completeness, "partial");
assert.equal(partial.data.overview_source, "dagster_fallback");
assert.deepEqual(Array.from(partial.data.missing_sections), ["data_sources", "input_source_matrix", "artifacts"]);
for (const key of ["data_source_status", "input_source_summary", "input_source_matrix", "artifacts_summary"])
  assert.equal(partial.data[key], null);
for (const key of ["data_sources_ok", "data_sources_total", "artifacts_today",
                   "input_sources_connected", "input_sources_data_only", "input_sources_waiting"])
  assert.equal(partial.data.summary[key], null);
for (const page of [partial.grid, partial.list]) {
  assert.match(page, /部分可用/);
  assert.match(page, /来源健康和产出统计缺失/);
  assert.doesNotMatch(page, /运行正常|0\/0|0 个源/);
}
assert.match(partial.grid, /未获取/);
assert.doesNotMatch(partial.grid, /impact-support-ink[^>]*>(缺失|未获取)</);

const partialFailed = await renderOverview(null, [{
  runId: "run-failed-1",
  jobName: "premarket_job",
  status: "failed",
  createdAt: new Date().toISOString(),
  startedAt: new Date().toISOString(),
  endedAt: new Date().toISOString(),
  tradeDate: new Date().toISOString().slice(0, 10),
  tags: { pipeline: "premarket" },
}]);
assert.equal(partialFailed.data.summary.failed_count, 1);
assert.match(partialFailed.grid, /存在异常/);
assert.match(partialFailed.grid, /来源健康和产出统计缺失/);
assert.doesNotMatch(partialFailed.grid, /运行正常/);

for (const [ok, total, failed, label] of [[0, 0, 0, "暂无数据源"], [5, 5, 0, "运行正常"], [5, 5, 1, "存在异常"], [1, 5, 0, "存在异常"]]) {
  const result = await renderOverview({
    task_runs: [], category_stats: {}, cron_jobs: [], input_source_matrix: [], overview_source: "api",
    data_completeness: "complete", data_source_status: { ok, total, error: total - ok, not_connected: 0 },
    input_source_summary: { total, connected: ok, data_only: 0, waiting: total - ok },
    artifacts_summary: { today_count: 0, recent_outputs: [] },
    summary: { total_runs: failed, today_runs: failed, success_count: 0, failed_count: failed,
               running_count: 0, pending_count: 0, data_sources_ok: ok, data_sources_total: total },
  });
  assert.ok(result.grid.includes(label));
  assert.ok(result.grid.includes(`${ok}/${total}`));
  assert.doesNotMatch(result.grid, /部分可用|未获取/);
  if (ok < total) {
    assert.match(result.grid, new RegExp(`impact-pressure-ink[^>]*>${ok}/${total}<`));
    assert.doesNotMatch(result.grid, new RegExp(`impact-support-ink[^>]*>${ok}/${total}<`));
  }
  if (label !== "运行正常") assert.doesNotMatch(result.grid, /运行正常/);
}
console.log("Scheduler overview hook and SSR: 6 scenarios passed");

const plans = await renderOverview({
  ...partial.data,
  cron_jobs: [
    { name: "daily", enabled: true, status: "RUNNING" },
    { name: "weekly", enabled: false, status: "STOPPED" },
    { name: "other", enabled: false, status: "UNKNOWN" },
  ],
});
assert.match(plans.grid, /已启用/);
assert.match(plans.grid, /已停用/);
assert.match(plans.grid, /状态待核/);
assert.doesNotMatch(plans.grid, /运行中/);
assert.match(plans.list, /近 30 日标记为运行中的记录/);
assert.doesNotMatch(plans.list, /当前运行中|实时活跃任务/);

const taskRuns = ["success", "partial_success", "degraded", "cancelled"].map((status, i) => ({
  run_id: `run-${i}`, task_name: `task-${status}`, task_type: "premarket", status,
  category: "other", step_count: 0, started_at: null, ended_at: null, trade_date: null,
}));
const windowResult = await renderOverview({
  ...partialFailed.data, overview_source: "api", task_runs: taskRuns,
  summary: { ...partialFailed.data.summary, total_runs: 106, returned_runs: 4 },
});
assert.match(windowResult.list, /已展示 4 \/ 共 106 条/);
assert.match(windowResult.list, /v338-kv-value">106</);
assert.match(partialFailed.list, /已展示 1 条明细/);
assert.doesNotMatch(partialFailed.list, /共 1 条/);

const oldFailure = { ...taskRuns[2], task_name: "A-old", run_id: "old", status: "blocked" };
const history = [...Array.from({ length: 100 }, (_, i) => ({ ...taskRuns[0], run_id: String(i), task_name: `B-${i}` })), oldFailure];
const requests = [];
const page = hookRunner("@/pages/TaskScheduleListPage", "TaskScheduleListPage", {
  "@/adapters/apiClient": {
    async fetchJson(path) {
      const params = new URL(path, "http://fixture.invalid").searchParams;
      requests.push(params);
      const offset = Number(params.get("offset")), limit = Number(params.get("limit"));
      const matched = history.filter(run => (params.get("status_group") !== "failed" || run.status === "blocked") &&
        (!params.get("search") || run.task_name.includes(params.get("search"))));
      if (params.get("sort_by") === "name") {
        const direction = params.get("sort_dir") === "asc" ? 1 : -1;
        matched.sort((a, b) => direction * a.task_name.localeCompare(b.task_name));
      }
      return { ...windowResult.data, offset, limit, filtered_total: matched.length, has_more: offset + limit < matched.length,
        task_runs: matched.slice(offset, offset + limit),
        summary: { ...windowResult.data.summary, total_runs: 101, failed_count: 1 },
      };
    },
  },
}, {}, new QueryClient());
async function pageControls() {
  page.flush();
  await tick();
  page.render();
  const [filters, table, nav] = React.Children.toArray(page.flush().props.children).at(-1).props.children;
  return { filters: filters.props, rows: table.props.runs, sort: table.props.onSort, table,
    prev: nav && nav.props.children[0].props, next: nav && nav.props.children[2].props };
}
page.render();
let controls = await pageControls();
assert.equal(controls.filters.matchedCount, 101);
assert.equal(controls.rows.length, 100);
assert.equal(controls.next.disabled, false);
controls.next.onClick();
controls = await pageControls();
assert.equal(requests.at(-1).get("offset"), "100");
assert.deepEqual(Array.from(controls.rows, row => row.run_id), ["old"]);
assert.equal(controls.next.disabled, true);
controls.sort("task_name");
controls = await pageControls();
assert.equal(requests.at(-1).get("offset"), "0");
assert.equal(requests.at(-1).get("sort_by"), "name");
assert.equal(requests.at(-1).get("sort_dir"), "asc");
assert.equal(controls.rows[0].task_name, "A-old");
const nameSortedMarkup = renderToStaticMarkup(React.createElement(StaticRouter, null, controls.table));
assert.match(nameSortedMarkup.split("<tbody")[1].split("</tr>")[0], />A-old</);
controls.sort("task_name");
controls = await pageControls();
assert.equal(requests.at(-1).get("sort_dir"), "desc");
assert.ok(controls.rows.every(row => row.run_id !== "old"));
controls.filters.setStatusFilter("failed");
controls = await pageControls();
assert.equal(requests.at(-1).get("offset"), "0");
assert.equal(requests.at(-1).get("status_group"), "failed");
assert.equal(controls.filters.matchedCount, 1);
assert.deepEqual(Array.from(controls.rows, row => row.run_id), ["old"]);
controls.filters.setQuery("A-old");
controls = await pageControls();
assert.equal(requests.at(-1).get("search"), "A-old");
assert.equal(controls.rows[0].run_id, "old");
page.unmount();
for (const markup of [windowResult.grid, windowResult.list]) assert.match(markup, /今日执行（北京时间）/);
assert.doesNotMatch(windowResult.grid, /当前交易日触发任务数/);
console.log("Task list requests the full window by status, page and search, with a Beijing day label");

const fallbackPage = await renderOverview(null, [
  { runId: "old", jobName: "gold_perp_ingestion_job", createdAt: new Date(Date.now() - 3600e3).toISOString(), status: "failed" },
  ...Array.from({ length: 100 }, (_, i) => ({
    runId: String(i), jobName: "premarket_job", createdAt: new Date().toISOString(), status: "success",
  })),
], { offset: 0, statusGroup: "all", search: "", sortBy: "name", sortDir: "asc" });
assert.equal(fallbackPage.data.filtered_total, 101);
assert.equal(fallbackPage.data.task_runs[0].run_id, "old");

const runReads = new Map();
const drawer = hookRunner("@/pages/SchedulerCenterPage", "TaskDetailDrawer", {
  "@/hooks/useScheduler": {},
  "@/adapters/scheduler": { fetchRunDetail: id => new Promise((resolve, reject) => runReads.set(id, { resolve, reject })) },
});
const renderDrawer = runId => {
  drawer.render({ runId, runType: "task", onClose() {} });
  return renderToStaticMarkup(drawer.flush());
};
const row = (id, title) => ({ run_id: id, task_type: title, events: [], steps: [], status: "success" });
renderDrawer("A");
renderDrawer("B");
runReads.get("B").resolve(row("B", "当前任务乙"));
await tick();
assert.match(renderDrawer("B"), /当前任务乙/);
runReads.get("A").resolve(row("A", "过期任务甲"));
await tick();
const afterLateResponse = renderDrawer("B");
assert.match(afterLateResponse, /当前任务乙/);
assert.doesNotMatch(afterLateResponse, /过期任务甲/);
renderDrawer("C");
drawer.unmount();
runReads.get("C").reject(new Error("late failure"));
await tick();
assert.equal(drawer.writesAfterUnmount, 0);
console.log("Scheduler grid drawer isolates switched runs and discarded late failures");

const pendingReads = new Map();
const cache = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
let fallbackCalls = 0;
const mocks = {
  "@/adapters/apiClient": {
    fetchJson(path, { signal }) {
      const days = new URL(path, "http://fixture.invalid").searchParams.get("days");
      assert.ok(!pendingReads.has(days), "identical windows share a request");
      const read = deferred();
      pendingReads.set(days, { ...read, signal });
      signal.addEventListener("abort", () => read.reject(new Error("cancelled")), { once: true });
      return read.promise;
    },
  },
  "@/adapters/dagster": {
    async fetchDagsterRuns() { fallbackCalls++; throw new Error("Dagster offline"); },
    async fetchDagsterSchedules() { return []; },
  },
};
const gridReader = hookRunner("@/hooks/useScheduler", "useSchedulerOverview", mocks, {}, cache);
const listReader = hookRunner("@/hooks/useScheduler", "useSchedulerOverview", mocks, {}, cache);
for (const reader of [gridReader, listReader]) { reader.render(30); reader.flush(); }
assert.equal(pendingReads.size, 1);
gridReader.render(7);
gridReader.flush();
assert.equal(pendingReads.get("30").signal.aborted, false);
listReader.unmount();
await tick();
assert.equal(pendingReads.get("30").signal.aborted, true);
assert.equal(fallbackCalls, 0, "cancelled windows must not start Dagster reads");
pendingReads.get("7").reject(new Error("overview offline"));
await tick();
assert.match(gridReader.flush().error.message, /overview offline.*Dagster offline/);
assert.equal(gridReader.flush().data, null);
gridReader.unmount();
console.log("Scheduler windows share active requests, cancel unused reads and disclose both failures");
