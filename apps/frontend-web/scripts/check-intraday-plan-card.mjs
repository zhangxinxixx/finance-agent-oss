import assert from "node:assert/strict";
import { QueryClient } from "@tanstack/react-query";
import { React, deferred, hookRunner, loader, renderToStaticMarkup, tick } from "./strategy-test-harness.mjs";

const calls = [];
let response;
const load = loader({ "@/adapters/apiClient": { fetchJson(path, init) {
  calls.push({ path, init });
  return Promise.resolve(response);
} } });
const api = load("@/adapters/intradayPlan");
const Decision = load("@/components/strategy/IntradayDecisionCard").IntradayDecisionCard;
const Drawer = load("@/components/strategy/IntradayOptionMapDrawer").IntradayOptionMapDrawer;
const render = (component, props) => renderToStaticMarkup(React.createElement(component, props));
const day = "2026-12-07";
const slot = { batch_id: "batch-1", slot_code: "ASIA_OPEN", sequence_no: 1, as_of: "2026-12-07T00:30:00Z" };
const book = { opportunity_id: "opp-1", role_rank: "secondary", primary_strategy: "S2", confirmation_strategy: "S3",
  execution_numbers: { worst_acceptable_price: "3611.74", stop_distance_usd: null, live_rr_at_latest_spot: null, live_rr: 7 } };
const dto = { schema_version: "intraday_plan.latest_ads.v1", asset: "XAUUSD", is_trade_instruction: false,
  strategy_day: day, current_batch: { ...slot, day_timeline: [slot] }, status: "available", reason_code: null,
  decision_card: { action_now: { state: "WAITING_FOR_SETUP", is_trade_instruction: false }, playbooks: [book] },
  live_quote_projection: { latest_spot_price: 3614, latest_spot_closed_at: "2026-12-07T01:30:00Z",
    source: "closed_5m", opportunity_id: "opp-1", price_status: "WAITING_FOR_SETUP", live_rr_at_latest_spot: null },
  cost_assumption: { estimated_cost_usd_per_oz: 0 }, option_price_map: null, data_quality: { status: "available" } };

for (const [state, title] of Object.entries({
  CANDIDATE_ACTIONABLE: "候选条件已满足", PATTERN_CONFIRMED_PRICE_MISSED: "形态成立，价格已错过",
  WAITING_FOR_SETUP: "等待入场条件", POSITION_MANAGEMENT: "优先管理模拟持仓",
  EVENT_PAUSE_WINDOW: "重大数据窗口 · 暂停新仓", WAIT_H1_RECOVERY: "等待 1H 收复",
  SESSION_CLOSED_OR_QUIET: "休市或静默期", DATA_SUSPENDED: "数据暂停", NO_TRADE: "观望",
})) {
  const input = structuredClone(dto);
  input.decision_card.action_now = { state, recovery_level: 3658, is_trade_instruction: false };
  const plan = api.normalizeIntradayLatest(input);
  const html = render(Decision, { card: plan.decision_card, batch: slot, quote: plan.live_quote_projection,
    cost: plan.cost_assumption.estimated_cost_usd_per_oz, historical: false });
  assert.equal(plan.decision_card.action_now.state, state);
  assert.ok(html.includes(title));
  assert.match(html, /S2 突破回踩（S3 假破收回确认）/);
  assert.match(html, /最差可接受价<\/dt><dd>3611.74/);
  assert.match(html, /最新报价 RR<\/dt><dd>—/);
  assert.match(html, /15m 止损 \/ 距离<\/dt><dd>— \/ —/);
  assert.match(html, /默认 0 点差/);
  if (state === "WAIT_H1_RECOVERY") assert.match(html, /收复位 3658/);
}
const card = { ...dto.decision_card, active_position: { direction: "LONG", entry_price: 3609,
  initial_r_usd: null, tp1_hit_at: "2026-12-07T00:40:00Z", current_stop_price: 3607.25 } };
const position = render(Decision, { card, batch: slot, historical: true });
assert.match(position, /入场 \/ 锁定初始 1R<\/dt><dd>3609 \/ —/);
assert.match(position, /08:40 已平半/);
assert.match(position, /15m 跟踪止损<\/dt><dd>3607.25/);

const empty = api.normalizeIntradayLatest({ ...dto, status: "empty", current_batch: null, strategy_day: null });
const emptyHtml = render(load("@/components/strategy/IntradayPlanWorkspace").IntradayPlanWorkspace, { latest: { data: empty } });
assert.match(emptyHtml, /暂无 XAUUSD 日内计划/);
assert.doesNotMatch(emptyHtml, /最新报价 RR|intraday-card/);

const map = { observed_strikes: [{ strike: 3700, call_oi: null, put_oi: 0 }],
  sync_basis: { status: "mapped", basis_usd: 20 },
  calculated_spot_zones: [{ strike: 3700, role: "call_wall", mapped_spot_band: [3679, 3681], state: "RETESTED_HELD" }],
  estimated_gamma: { gamma_flip_gc_proxy: 3647, gamma_flip_spot_proxy: 3627, dealer_position_unknown: true } };
const mapped = render(Drawer, { map });
assert.match(mapped, /观测到的期货行权价[\s\S]*换算后的现货区间[\s\S]*估计的 Gamma 位置/);
assert.match(mapped, /3679–3681<\/td><td>回踩守住/);
assert.match(mapped, /<td>3700<\/td><td>—<\/td><td>0<\/td>/);
assert.match(mapped, /做市商持仓未知/);
const gc = render(Drawer, { map: { ...map, sync_basis: { status: "unmapped" } } });
assert.match(gc, /同刻基差还没换到现货/);
assert.match(gc, /期货 Gamma 翻转位 3647/);
assert.doesNotMatch(gc, /3679|3681|3627/);

const signal = new AbortController().signal;
response = dto;
assert.equal(await api.fetchIntradayLatest(signal), dto);
response = { asset: "XAUUSD", is_trade_instruction: false, schema_version: "intraday_plan.by_day_ads.v1",
  strategy_day: day, batches: [], opportunities: [], positions: [], visibility_summary: [] };
assert.equal(await api.fetchIntradayDay(day, signal), response);
assert.deepEqual(calls.map(c => c.path), ["/api/intraday-plan/latest?asset=XAUUSD", "/api/intraday-plan/by-day?asset=XAUUSD&strategy_day=2026-12-07"]);
assert.ok(calls.every(c => c.init.signal === signal && c.init.method === undefined));
assert.throws(() => api.normalizeIntradayDay(response, "2026-12-06"), /策略日不符/);
assert.throws(() => api.normalizeIntradayLatest({ ...dto, asset: "GC" }), /无法核验/);
const historySlot = { ...slot, batch_id: "batch-frozen", slot_code: "EVENT_PRE_WARNING" };
const historyLatest = { ...dto, current_batch: { ...slot, day_timeline: [historySlot, slot] } };
const frozen = { ...historySlot, decision_card: { action_now: { state: "EVENT_PAUSE_WINDOW" }, playbooks: [{
  ...book, execution_numbers: { live_spot_price: 3500, live_rr: 1.57 },
}] }, option_price_map: null };
const historyLoad = loader({
  react: { ...React, useState: init => React.useState(init === null ? historySlot.batch_id : init) },
  "@/hooks/useIntradayPlan": { useIntradayPlanDay: requested => {
    assert.equal(requested, day);
    return { data: { batches: [frozen] } };
  } },
});
const historyHtml = render(historyLoad("@/components/strategy/IntradayPlanWorkspace").IntradayPlanWorkspace, { latest: { data: historyLatest } });
assert.match(historyHtml, /历史封存 · 仅供复盘/);
assert.match(historyHtml, /封存报价 RR<\/dt><dd>1.57/);
assert.match(historyHtml, /批次闭合现货<\/dt><dd>3500/);
assert.doesNotMatch(historyHtml, /3614|默认 0 点差|closed_5m/);

const requests = [];
const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const hook = hookRunner("@/hooks/useIntradayPlan", "useIntradayPlan", {
  "@/adapters/apiClient": { fetchJson: (_path, { signal }) => {
    const request = { signal, pending: deferred() };
    requests.push(request);
    return request.pending.promise;
  } },
}, {}, client);
hook.render(false); hook.flush();
assert.equal(requests.length, 0);
hook.render(true); hook.flush();
requests[0].pending.resolve(dto);
await tick();
const first = hook.render(true);
assert.equal(first.data, dto);
const retry = first.refetch();
requests[1].pending.reject(new Error("offline"));
await retry;
const cached = hook.render(true);
assert.ok(cached.isError);
assert.equal(cached.data, dto);
const last = cached.refetch();
hook.unmount();
assert.ok(requests[2].signal.aborted);
requests[2].pending.resolve(dto);
await last;
client.clear();
console.log("Intraday plan card PASS: ADS routes and identity, 8 action states and NO_TRADE, nulls, frozen history and position, empty plan, 3 option tiers, GC-only fallback, cached refresh failure and abort.");
