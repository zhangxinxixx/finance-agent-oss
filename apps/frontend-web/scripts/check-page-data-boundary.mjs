import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { dirname, resolve } from "node:path";
import { assertPageRequestAllowed, classifyPageRequest, summarizeEvidenceRecord } from "../src/adapters/pageDataBoundary.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

const allowedCases = [
  ["/api/xauusd-structure/latest?asset=XAUUSD", "dws"],
  ["/api/xauusd-structure/jobs/test-run", "ads"],
  ["/api/gold/workspace/drafts/test-task", "ads"],
  ["/api/gold/workspace/revisions/test-task", "output"],
  ["/api/monitoring/system-health/latest", "ads"],
  ["/api/monitoring/warehouse-freshness/latest", "ads"],
  ["/api/news/grok/alerts?content_kind=institutional_view", "ads"],
  ["/api/news/grok/translations/pending", "ads"],
  ["/api/llm/audits?limit=50", "ads"],
  ["/api/research/workbench", "dws"],
  ["/api/research/workbench/versions?limit=30", "dws"],
  ["/api/research/workbench/fulltext?result_id=exact&view_id=current", "dws"],
  ["/api/research/workbench?mode=frozen&snapshot=snapshot-1&run=run-1", "dws"],
  ["/api/market/candles?asset=XAUUSD&timeframe=1h", "dws"],
  ["/api/options/decision?date=2026-10-09", "dws"],
  ["/api/market/monitor/history?timeframe=1M&limit=30", "dws"],
  ["/api/market/fedwatch/latest", "ads"],
  ["/api/market/fedwatch/history?limit=30", "ads"],
  ["/api/events/calendar-summary", "dws"],
  ["/api/reports/report-1/analysis", "output"],
  ["/api/final-report/latest", "output"],
  ["/api/data-sources/status?view=ads", "ads"],
  ["/api/runs/run-1?view=ads", "ads"],
  ["/api/processing/trace/trace-1?view=ads", "ads"],
  ["/api/tasks/premarket/preflight", "ads"],
];

for (const [path, layer] of allowedCases) {
  const result = assertPageRequestAllowed(path);
  assert.equal(result.layer, layer, `${path} should be classified as ${layer}`);
}

assert.deepEqual(classifyPageRequest("/api/research/workbench"), {
  allowed: true, layer: "dws", reason: "page-read-model",
});

assert.equal(classifyPageRequest("/api/xauusd-structure/jobs/test-run").reason, "task-status");
assert.equal(classifyPageRequest("/api/xauusd-structure/replay").reason, "explicit-write-operation");

const blockedCases = [
  "/api/xauusd-structure/jobs/test-run/internal",
  "/api/monitoring/system-health/debug",
  "/api/news/grok/translations/internal",
  "/api/llm/audits/call-1",
  "/api/llm/audits/call-1?include_content=true",
  "/api/research",
  "/api/research/workbenches",
  "/api/research/workbench-internal",
  "/api/research/workbench/",
  "/api/research/workbench/snapshot-1",
  "/api/research/workbench/versions/",
  "/api/research/workbench/fulltext/",
  "/api/research/workbench/versions/internal",
  "/api/research/workbench/fulltext/internal",
  "/api/research/workbench/raw",
  "/api/research/workbench/parsed",
  "/api/research/workbench/ods",
  "/api/research/workbench/dwd",
  "/api/research/workbench/artifact",
  "https://example.com/api/research/workbench?mode=frozen",
  "//example.com/api/research/workbench",
  "/api/raw/news/1",
  "/api/parsed/cme/1",
  "/api/ods/options",
  "/api/reports/report-1/%72aw/input",
  "/api/reports-internal/rows",
  "/api/reports/%E0%A4%A",
  "/api/dwd/candles",
  "/api/runs/run-1/artifacts",
  "/api/runs/run-1/logs",
  "/api/reports/report-1/analysis-inputs",
  "/api/source-trace/by-artifact/a-1",
  "/api/jin10/flash?limit=10",
  "/api/jin10/calendar",
  "/api/news/feishu-jin10/messages/latest",
  "/api/data-sources/status",
  "/api/processing/overview",
  "https://example.com/api/data.json",
  "https://www.tradingview.com/widgetembed/?symbol=OANDA%3AXAUUSD",
  "https://www.tradingview.com/chart/?symbol=OANDA%3AXAUUSD",
  "/api/unclassified/internal",
];

for (const path of blockedCases) {
  assert.equal(classifyPageRequest(path).allowed, false, `${path} must be blocked`);
  assert.throws(() => assertPageRequestAllowed(path), { name: "PageDataBoundaryError" });
}

const evidenceSummary = summarizeEvidenceRecord({
  source_name: "CME",
  status: "available",
  source_url: "https://www.cmegroup.com/markets/metals/precious/gold.html",
  raw_path: "storage/raw/cme/bulletin.pdf",
  parsed_path: "storage/parsed/cme/bulletin.json",
  artifact_path: "storage/features/cme/features.json",
  payload: { secret: "raw response" },
});
assert.deepEqual(evidenceSummary, {
  source_name: "CME",
  status: "available",
  source_url: "https://www.cmegroup.com/markets/metals/precious/gold.html",
});
assert.equal(summarizeEvidenceRecord("storage/raw/cme/bulletin.pdf"), null, "standalone lower-layer paths must not be copied");

// The boundary-only mode needs no installed frontend dependencies.
if (!process.argv.includes("--boundary-only")) {
  const { default: ts } = await import("typescript");
  const apiClient = await readFile(resolve(root, "src/adapters/apiClient.ts"), "utf8");
  const configuredDagster = "http://127.0.0.1:5300/graphql";
  const clientSource = apiClient
    .replaceAll('"@/adapters/pageDataBoundary.mjs"', JSON.stringify(pathToFileURL(resolve(root, "src/adapters/pageDataBoundary.mjs")).href))
    .replaceAll("import.meta.env", JSON.stringify({ VITE_DAGSTER_GRAPHQL_URL: configuredDagster }));
  const compiledClient = ts.transpileModule(clientSource, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const client = await import(`data:text/javascript;base64,${Buffer.from(compiledClient).toString("base64")}`);
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url) => {
    requests.push(url);
    return new Response(JSON.stringify({ status: "available" }), { status: 200 });
  };
  try {
    for (const path of blockedCases) {
      await assert.rejects(client.fetchJson(path), { name: "PageDataBoundaryError" });
    }
    assert.equal(requests.length, 0, "blocked requests must never reach fetch");
    assert.equal((await client.fetchJson("/api/events/calendar-summary")).status, "available");
    const workbenchPath = "/api/research/workbench?mode=frozen&snapshot=snapshot-1&run=run-1";
    assert.equal((await client.fetchJson(workbenchPath)).status, "available");
    await client.fetchJson(configuredDagster);
    assert.deepEqual(requests, ["/api/events/calendar-summary", workbenchPath, configuredDagster]);
  } finally {
    globalThis.fetch = originalFetch;
  }

  const directFetchFiles = [
    "src/components/charts/TradingViewChart.tsx",
    "src/adapters/eventFlow.ts",
    "src/adapters/knowledge.ts",
    "src/adapters/dagster.ts",
  ];
  for (const relativePath of directFetchFiles) {
    const source = await readFile(resolve(root, relativePath), "utf8");
    assert.doesNotMatch(source, /\bfetch\s*\(/, `${relativePath} must use the shared page request client`);
  }

  const { loader, React, renderToStaticMarkup, hookRunner } = await import("./strategy-test-harness.mjs");
  const rows = [
    ["DEGRADED", "degraded"],
    ["READY", undefined],
    ["READY", "closed"],
    ["BLOCKED", "open"],
    ["READY", "open"],
  ].map(([status, gate], index) => ({
    source_key: `feed-${index}`, source_name: `Feed ${index}`, source_group: "macro", source_type: "api",
    status: "ok", configured: true, analysis_ready: true, gate_state: gate,
    consumption_status: status, consumption_reason: gate === "degraded" ? "freshness_stale"
      : gate === "closed" ? "stale_ready_reason" : undefined,
    gating_reason: gate === "closed" ? "collector_failed" : undefined,
  }));
  const mocks = { "@/adapters/apiClient": { fetchJson: async path => path.includes("/data-sources/status") ? { sources: rows } : null } };
  const data = await loader(mocks)("@/adapters/dataIngestion").fetchDataIngestionData();
  assert.deepEqual(Array.from(data.view_model.sources, s => s.pipeline_health.downstreamStatus),
    ["DEGRADED", "UNKNOWN", "BLOCKED", "BLOCKED", "READY"]);
  const page = hookRunner("@/pages/DataIngestionPage", "DataIngestionPage", {
    ...mocks, "@/hooks/useDataIngestion": { useDataIngestion: () => ({ data }) },
    "react-router-dom": { useSearchParams: () => [new URLSearchParams()] },
  });
  const tree = page.render();
  const html = renderToStaticMarkup(tree);
  assert.match(html, />输入降级<\/span>/);
  assert.match(html, />未知 \/ 待核验<\/span>/);
  assert.match(html, /freshness_stale/);
  assert.match(html, /collector_failed/);
  assert.doesNotMatch(html, /stale_ready_reason/);
  assert.equal((html.match(/输入已就绪/g) ?? []).length, 1);
  function tabs(node) {
    if (!React.isValidElement(node)) return [];
    return node.props.role === "tab" ? [node] : React.Children.toArray(node.props.children).flatMap(tabs);
  }
  for (const [label, visible, hidden, detail] of [
    ["输入可用 (1)", /Feed 4/, /Feed [0-3]/, "输入已就绪"],
    ["输入降级 (1)", /Feed 0/, /Feed [1-4]/, "部分可用"],
    ["未知 / 待核验 (1)", /Feed 1/, /Feed [0234]/, "输入状态待核验"],
    ["输入阻断 (2)", /Feed 2.*Feed 3/, /Feed [014]/, "输入尚未就绪"],
  ]) {
    tabs(tree.props.toolbar).find(tab => tab.props.children === label).props.onClick();
    const filtered = renderToStaticMarkup(page.flush());
    assert.match(filtered, visible);
    assert.doesNotMatch(filtered, hidden);
    assert.ok(filtered.includes(detail));
    if (detail !== "输入已就绪") assert.doesNotMatch(filtered, /输入已就绪/);
  }
  page.unmount();

  const router = loader()("react-router-dom");
  for (const [status, message] of [
    [403, "请输入审计读取令牌后重试。"],
    [503, "当前访问方式无法读取研究原稿。请联系系统管理员。"],
  ]) {
    const error = new client.ApiError("internal diagnostic", {
      status, url: "/api/gold/workspace/drafts/test-task", responseBody: "private response",
    });
    const DraftPage = loader({
      "@/adapters/apiClient": client,
      "@tanstack/react-query": { useQuery: () => ({ isError: true, error }), useQueryClient: () => ({}) },
      "react-router-dom": { ...router, useParams: () => ({ taskId: "test-task" }) },
    })("@/pages/GoldMacroDraftPage").default;
    const markup = renderToStaticMarkup(React.createElement(router.StaticRouter, { location: "/reports/drafts/test-task" },
      React.createElement(DraftPage)));
    assert.ok(markup.includes(message));
    assert.doesNotMatch(markup, /internal diagnostic|private response|\/api\/gold/);
    assert.equal(markup.includes('type="password"'), status === 403);
  }

  const { QueryClient } = await import("@tanstack/react-query");
  const { tick } = await import("./strategy-test-harness.mjs");
  const draftPath = "/api/gold/workspace/drafts/test-task";
  const draftFixture = {
    task_id: "test-task", trade_date: "2026-06-18", as_of: "2026-06-18T08:00:00Z",
    model: "test-model", body_markdown: "经授权的原稿", review_issues: [],
    review_status: "needs_revision", publish_allowed: false,
  };
  const fixtureToken = "audit-fixture-token";
  const tokenReads = [];
  const draftPage = hookRunner("@/pages/GoldMacroDraftPage", "default", {
    "react-router-dom": { ...router, useParams: () => ({ taskId: "test-task" }) },
    "@/adapters/apiClient": {
      ...client,
      async fetchJson(path, init) {
        assert.equal(path, draftPath);
        const token = init.headers?.["X-Finance-Audit-Token"];
        tokenReads.push(token);
        if (token !== fixtureToken) throw new client.ApiError("forbidden", { status: 403, url: path });
        return draftFixture;
      },
    },
  }, { FormData: class { constructor(form) { this.form = form; } get(name) { return this.form[name]; } } }, new QueryClient());
  const renderDraft = tree => renderToStaticMarkup(React.createElement(router.StaticRouter, { location: "/reports/drafts/test-task" }, tree));
  function findNode(node, predicate) {
    if (!React.isValidElement(node)) return undefined;
    if (predicate(node)) return node;
    for (const child of React.Children.toArray(node.props.children)) {
      const found = findNode(child, predicate);
      if (found) return found;
    }
  }
  async function settleDraft() {
    draftPage.flush();
    await tick();
    return draftPage.render();
  }
  draftPage.render();
  let draftTree = await settleDraft();
  assert.match(renderDraft(draftTree), /type="password"/);
  let reset = false;
  findNode(draftTree, node => node.type === "form").props.onSubmit({
    preventDefault() {},
    currentTarget: { auditToken: fixtureToken, reset() { reset = true; } },
  });
  assert.equal(reset, true);
  draftTree = await settleDraft();
  assert.match(renderDraft(draftTree), /经授权的原稿/);
  assert.ok(!renderDraft(draftTree).includes(fixtureToken));
  findNode(draftTree, node => node.props.children === "清除会话令牌").props.onClick();
  draftTree = await settleDraft();
  assert.match(renderDraft(draftTree), /type="password"/);
  assert.doesNotMatch(renderDraft(draftTree), /经授权的原稿/);
  assert.deepEqual(tokenReads, [undefined, fixtureToken, undefined]);
  draftPage.unmount();

  const { createServer: createHttpServer } = await import("node:http");
  const { createServer: createViteServer } = await import("vite");
  const proxied = [];
  const upstream = createHttpServer((req, res) => {
    const token = req.headers["x-finance-audit-token"];
    proxied.push(token);
    res.writeHead(token === fixtureToken ? 200 : 403, { "Content-Type": "application/json" });
    res.end(JSON.stringify(token === fixtureToken ? draftFixture : { detail: "forbidden" }));
  });
  await new Promise((resolve, reject) => upstream.listen(0, "127.0.0.1", resolve).once("error", reject));
  const target = `http://127.0.0.1:${upstream.address().port}`;
  const proxyEnvironment = {
    VITE_PROXY_TARGET: target, GOLD_WORKSPACE_API_TARGET: target, FINANCE_AGENT_AUDIT_READER_TOKEN: fixtureToken,
  };
  const savedEnvironment = Object.fromEntries(Object.keys(proxyEnvironment).map(key => [key, process.env[key]]));
  Object.assign(process.env, proxyEnvironment);
  let vite;
  try {
    vite = await createViteServer({
      root, configFile: resolve(root, "vite.config.ts"), logLevel: "error",
      server: { host: "127.0.0.1", hmr: false },
    });
    await vite.listen(0);
    const base = `http://127.0.0.1:${vite.httpServer.address().port}`;
    for (const path of [draftPath, "/api/scheduler/day-calls?day=2026-12-12", "/api/gold/workspace/revisions/test-task", "/api/llm/audits?limit=5", "/api/llm/audits/test-audit"]) {
      const response = await fetch(base + path);
      assert.equal(response.status, 200, path);
      assert.equal((await response.json()).body_markdown, draftFixture.body_markdown);
      assert.equal(proxied.at(-1), fixtureToken);
    }
    for (const [path, init] of [
      [draftPath, { headers: { "X-Finance-Audit-Token": "explicit-invalid" } }],
      [draftPath, { headers: { "X-Forwarded-For": "203.0.113.7" } }],
      [draftPath, { headers: { Origin: "http://cross-origin.invalid" } }],
      [draftPath, { method: "POST" }],
      ["/api/gold/workspace", {}],
      ["/api/llm/audits-other", {}],
      ["/api/scheduler/day-map", {}],
      ["/api/scheduler/day-calls/raw", {}],
      ["/api/scheduler/day-calls", { headers: { Origin: "https://cross-origin.invalid" } }],
    ]) {
      assert.equal((await fetch(base + path, init)).status, 403, path);
      assert.equal(proxied.at(-1), init.headers?.["X-Finance-Audit-Token"], path);
    }
    const explicit = await fetch(base + draftPath, {
      headers: { "X-Finance-Audit-Token": fixtureToken, "X-Forwarded-For": "203.0.113.7" },
    });
    assert.equal(explicit.status, 200);
    await explicit.json();
    const source = await fetch(base + "/src/adapters/goldWorkspace.ts");
    assert.equal(source.status, 200);
    assert.ok(!(await source.text()).includes(fixtureToken));
  } finally {
    if (vite) await vite.close();
    upstream.closeAllConnections();
    await new Promise(resolve => upstream.close(resolve));
    for (const [key, value] of Object.entries(savedEnvironment)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }

  const calls = [];
  const projected = loader({
    "@tanstack/react-query": { useQuery: options => options },
    "@/adapters/apiClient": { fetchJson: async (path, init) => calls.push({ path, init }) },
  });
  const sections = projected("@/adapters/systemHealth").useSystemHealth();
  const audit = projected("@/adapters/llmAudit").useLlmAudit(50);
  const signal = new AbortController().signal;
  for (const query of [...Object.values(sections), audit]) await query.queryFn({ signal });
  assert.deepEqual(calls.map(call => call.path), [
    "/api/monitoring/system-health/latest", "/api/monitoring/warehouse-freshness/latest",
    "/api/news/grok/alerts", "/api/news/grok/translations/pending", "/api/llm/audits?limit=50&offset=50",
  ]);
  assert.ok(calls.every(({ path, init }) => init.signal === signal && (init.method ?? "GET") === "GET"
    && classifyPageRequest(path).layer === "ads"));

}

console.log(process.argv.includes("--boundary-only")
  ? "page data boundary-only checks passed (client integration skipped)"
  : "page data boundary behavior checks passed");
