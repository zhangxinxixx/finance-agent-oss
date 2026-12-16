import assert from "node:assert/strict";
import { React, renderToStaticMarkup, loader, liveRaw, liveModel, cases } from "./strategy-test-harness.mjs";

const load = loader();
const { LiveStrategyWorkspace } = load("@/components/strategy/LiveStrategyWorkspace");

function samplePaAnalysis(status = "accepted") {
  return {
    status,
    generated_at: "2026-11-27T06:00:00Z",
    input_cutoff: "2026-11-27T05:45:00Z",
    model: "test-model-v1",
    prompt_version: "pa.v1",
    bias_summary: "15m structure turned constructive; 1h remains below major lower high.",
    timeframes: [
      {
        timeframe: "15m",
        trend: "bullish",
        headline: "Short-term break above prior swing high",
        last_event: "CHoCH and prior high break",
        key_level: 3645,
        latest_closed_time: "2026-11-27T05:45:00Z",
      },
      {
        timeframe: "1h",
        trend: "reversal_candidate",
        headline: "Steep trendline cleared",
        last_event: "Testing overhead supply",
        key_level: 3690,
        latest_closed_time: "2026-11-27T05:00:00Z",
      },
    ],
    confirmation_ladder: [
      { step_id: "s1", label: "15m downtrend broken", status: "met", level: 3585.738, evidence: "Closed above resistance" },
      { step_id: "s2", label: "Break short-term resistance", status: "in_progress", level: 3645, evidence: "Approaching supply" },
      { step_id: "s3", label: "Break 1h major lower high", status: "pending", level: 3690, evidence: null },
    ],
    zones: [
      { low: 3550, high: 3560, kind: "support", label: "结构支撑", role: "15m structure defense", source: "llm_pa" },
      { low: 3685, high: 3705, kind: "resistance", label: "核心阻力", role: "1h major lower high band", source: "llm_pa" },
      { low: 3585.738, high: 3585.738, kind: "pivot", label: "多空分界", role: "Breakout strength pivot", source: "llm_pa" },
    ],
    regime_switches: [
      { level: 3550, direction: "below", severity: "invalidate", title: "15m uptrend invalid", implication: "Return to range/downtrend review." },
      { level: 3705, direction: "above", severity: "strengthen", title: "Medium-term reversal strengthened", implication: "Watch pullback holds above 3705." },
    ],
    setup_notes: [
      { setup_id: null, direction: "long", priority: "primary", kind: "pullback", label: "等待回踩确认" },
      { setup_id: null, direction: "short", priority: "counter_trend", kind: "reversal", label: "仅阻力区假突破" },
    ],
    research_notes: ["Wave count note stays informational only."],
    missing_inputs: ["4h chart"],
    source_refs: [],
  };
}

function renderWorkspace(data) {
  return renderToStaticMarkup(React.createElement(LiveStrategyWorkspace, {
    data,
    isLoading: false,
    error: null,
    tradeDate: "2026-11-27",
    dailyUpdatedAt: "2026-11-27T05:00:00Z",
    onRefresh() {},
  }));
}

function switchesSection(html) {
  const match = html.match(/<section[^>]*aria-label="改判条件"[^>]*>[\s\S]*?<\/section>/);
  assert.ok(match, "the regime-switch section renders");
  return match[0];
}

await cases([
  ["PA-empty-state-no-fabrication", async () => {
    const data = await liveModel(liveRaw("accepted"));
    assert.equal(data.pa_analysis, null, "absent pa_analysis normalizes to null");
    const html = renderWorkspace(data);
    assert.match(html, /strategy-kpi-rail/, "top KPI rail renders deterministic facts");
    assert.match(html, /正式日结基线/, "formal Gold baseline label is visible");
    assert.equal((html.match(/class="v338-panel strategy-pa-pending"/g) ?? []).length, 1, "absent pa_analysis renders exactly one compact pending strip");
    assert.match(html, /后端尚未提供 LLM 盘面分析；页面不补造分周期结构、确认进度、价格行为区与改判条件。/);
    assert.doesNotMatch(html, /strategy-pa-overview|strategy-pa-zones|strategy-pa-switches|strategy-pa-footnote/, "empty state avoids repeated placeholder cards");
    assert.doesNotMatch(html, /3,645|3645|3,427|3427|Y浪/, "no hardcoded reference draft figures leak into empty state");
  }],
  ["PA-accepted-six-section-order", async () => {
    const raw = liveRaw("accepted");
    raw.pa_analysis = samplePaAnalysis("accepted");
    const data = await liveModel(raw);
    const html = renderWorkspace(data);

    const idxHeader = html.indexOf("strategy-kpi-rail");
    const idxOverview = html.indexOf("strategy-pa-overview");
    const idxPrimary = html.indexOf("workbench-strategy-primary-grid");
    const idxZones = html.indexOf("strategy-pa-zones");
    const idxScenarios = html.indexOf("live-strategy-scenarios");
    const idxSwitches = html.indexOf("strategy-pa-switches");
    const idxFootnote = html.indexOf("strategy-pa-footnote");
    assert.ok(
      idxHeader > 0 && idxHeader < idxOverview && idxOverview < idxPrimary
      && idxPrimary < idxZones && idxZones < idxScenarios
      && idxScenarios < idxSwitches && idxSwitches < idxFootnote,
      "six-section reading order must stay monotonic",
    );

    assert.doesNotMatch(html, /strategy-pa-pending/, "pending strip is hidden when readable analysis exists");
    assert.match(html, /模型推断 · 已过质量门/);
    assert.match(html, /1 \/ 3/, "confirmation progress counts met steps");
    assert.match(html, /模型注记：优先方案 · 回踩 · 等待回踩确认/);
    assert.match(html, /模型注记：逆势参考 · 反转 · 仅阻力区假突破/);
    assert.match(html, /研究注记（不参与策略判定）/);
    assert.match(html, /4h chart/);

    // High-to-low sort order within zones table and regime switches list
    const zonesHtml = html.match(/class="v338-panel strategy-pa-zones"[\s\S]*?<\/section>/)?.[0] ?? "";
    assert.ok(zonesHtml.indexOf("3,685 – 3,705") > 0 && zonesHtml.indexOf("3,685 – 3,705") < zonesHtml.indexOf("3,585.738"));
    assert.ok(zonesHtml.indexOf("3,585.738") < zonesHtml.indexOf("3,550 – 3,560"));
    const rows = switchesSection(html).match(/<li\b[\s\S]*?<\/li>/g) ?? [];
    assert.equal(rows.length, 2);
    assert.match(rows[0], /data-severity="strengthen"[\s\S]*3,705 上方[\s\S]*Medium-term reversal strengthened[\s\S]*<p>Watch pullback holds above 3705\.<\/p>/);
    assert.match(rows[1], /data-severity="invalidate"[\s\S]*跌破 3,550[\s\S]*15m uptrend invalid/);
  }],
  ["PA-switches-show-only-supplied-levels-and-implications", async () => {
    const raw = liveRaw();
    raw.pa_analysis = { status: "accepted", regime_switches: [] };
    assert.match(switchesSection(renderWorkspace(await liveModel(raw))), /本次分析未给出改判条件。/);
    raw.pa_analysis.regime_switches = [
      { level: null, direction: "below", severity: "unknown" },
      { level: 101.25, direction: "above", severity: "continue", title: "上涨延续" },
    ];
    const section = switchesSection(renderWorkspace(await liveModel(raw)));
    assert.match(section, /101\.25 上方[\s\S]*上涨延续[\s\S]*跌破价位未提供[\s\S]*待核验/);
    assert.doesNotMatch(section, /（延续）|<p>|跌破 0/);
  }],
  ["PA-observe-only-mutes-and-withholds-setup-notes", async () => {
    const raw = liveRaw("accepted");
    raw.pa_analysis = samplePaAnalysis("observe_only");
    const data = await liveModel(raw);
    const html = renderWorkspace(data);
    assert.match(html, /模型推断 · 未过质量门，仅观察/);
    assert.doesNotMatch(switchesSection(html), /data-severity=/);
    assert.doesNotMatch(html, /live-strategy-scenario-pa-note/, "observe_only notes must not annotate execution setups");
    const timeframesSection = html.match(/class="strategy-pa-timeframes"[\s\S]*?<\/table>/)?.[0] ?? "";
    assert.doesNotMatch(timeframesSection, /var\(--up\)|var\(--down\)|var\(--warn\)/, "observe_only dims directional trend emphasis");
  }],
  ["PA-blocked-live-gate-degrades-accepted-pa", async () => {
    const raw = liveRaw("accepted");
    raw.feasibility.data_ready = false;
    raw.pa_analysis = samplePaAnalysis("accepted");
    const data = await liveModel(raw);
    const html = renderWorkspace(data);
    assert.match(html, /模型推断 · 当前不可核验，仅供复盘/);
    assert.doesNotMatch(switchesSection(html), /data-severity=/);
    assert.doesNotMatch(html, /live-strategy-scenario-pa-note/, "blocked data gate hides LLM setup annotations");
    assert.doesNotMatch(html, /live-strategy-active-plan/, "blocked data gate keeps active plan hidden");
  }],
  ["PA-unavailable-shows-explicit-empty-state", async () => {
    const raw = liveRaw("accepted");
    raw.pa_analysis = { status: "unavailable", timeframes: [{ timeframe: "15m", trend: "bullish" }] };
    const data = await liveModel(raw);
    const html = renderWorkspace(data);
    assert.equal((html.match(/class="v338-panel strategy-pa-pending"/g) ?? []).length, 1);
    assert.match(html, /本次 LLM 盘面分析不可用；页面不补造分周期结构、确认进度、价格行为区与改判条件。/);
    assert.doesNotMatch(html, /strategy-pa-overview|strategy-pa-zones|strategy-pa-switches|strategy-pa-footnote/);
  }],
]);
