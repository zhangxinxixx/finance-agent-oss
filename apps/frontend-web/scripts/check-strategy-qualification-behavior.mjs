import assert from 'node:assert/strict';
import { React, renderToStaticMarkup, loader, liveRaw, liveModel, overview, cases, hookRunner, deferred, tick } from './strategy-test-harness.mjs';

// Render the actual page and child components. Only data hooks and router
// context are mocked, so missing call-site qualification props stay observable.
function pageMarkup(data, view, request = {}, dailyOverrides = {}) {
  const daily = { data: overview(), isLoading: false, isError: false, error: null, selectedStrategyCardId: 'latest',
    isDetailLoading: false, detailError: null, isTraceLoading: false, traceError: null, assetOptions: [], selectStrategyCard() {}, refetch() {}, ...dailyOverrides };
  let readingDrawerState = false;
  const react = { ...React, useState(initial) {
    if (initial === 'XAUUSD') return [request.selectedAsset ?? 'XAUUSD', () => {}];
    if (initial === 'short' || initial === 'current') { readingDrawerState = true; return [view, () => {}]; }
    if (readingDrawerState) { readingDrawerState = false; assert.equal(initial, false); return [request.drawerOpen ?? true, () => {}]; }
    return React.useState(initial);
  } };
  const load = loader({ react,
    '@/adapters/apiClient': { ApiError: class ApiError extends Error {}, fetchJson() { throw new Error('Unexpected session request'); } },
    'react-router-dom': { useLocation: () => ({ state: null }) },
    '@/hooks/useIntradayPlan': { useIntradayPlan: () => ({ isPending: true }) },
    '@/hooks/useLiveStrategy': { useLiveStrategy: () => ({ data, isLoading: false, error: null, refetch() {}, ...request }) },
    '@/hooks/useGoldAnalysisRefresh': { useGoldAnalysisRefresh: (onCompleted) => {
      request.captureCompleted?.(onCompleted);
      return request.analysisState ?? { phase: 'idle', message: '', task: null, taskId: null, lookupError: false, busy: false, start() {}, clearUncertain() {} };
    } },
    '@/adapters/goldWorkspace': { fetchGoldWorkspace: request.fetchGoldWorkspace ?? (async () => ({ research: { run_id: 'synthetic-run', status: 'available' } })) },
    '@/hooks/useStrategy': { useStrategy: () => daily },
    '@/hooks/useStrategyPageState': { DEFAULT_STRATEGY_ASSET: 'XAUUSD', STRATEGY_WINDOW_TABS: [{ value: 'all', label: '全部' }], useStrategyPageState: () => ({
      selectedWindow: 'all', setSelectedWindow() {}, setSelectedRegime() {}, assetTabs: [], regimeTabs: [], activeRegime: 'all',
      selectedAssetSummary: null, visibleHistory: daily.data?.history ?? [], selectedWindowLabel: '全部', selectedRegimeLabel: '全部',
    }) },
    '@/hooks/useShadowEvaluation': { useLatestShadowEvaluation: () => ({ data: null, isLoading: false, isUnavailable: true, error: null, refetch() {} }) },
    '@/hooks/useShadowEvaluationHistory': { useShadowEvaluationHistory: () => ({ data: null, isLoading: false, isUnavailable: true, error: null, refetch() {} }) },
  }, { window: {
    setTimeout: request.setTimeout ?? ((callback) => { callback(); return 1; }),
    clearTimeout() {},
  } });
  return renderToStaticMarkup(React.createElement(load('@/pages/StrategyPage').StrategyPage));
}
const text = html => html.replace(/<[^>]*>/g, '');
const noActive = html => {
  assert.equal(/live-strategy-scenario-active|当前场景：<b>(?:多头|空头)/.test(html), false, 'unqualified scenarios cannot be marked as current');
  assert.equal(/live-strategy-active-plan/.test(html), false, 'unqualified current view cannot show an active plan');
};
const reasonOf = html => html.match(/aria-label="当前参考资格"[\s\S]*?<p>(.*?)<\/p>/)?.[1];

function workspaceFixture(runId = 'synthetic-run') {
  return { research: {
    status: 'current', latest_status: 'available', run_id: runId, report_id: 'synthetic-report',
    snapshot_id: 'synthetic-snapshot', trade_date: '2026-10-21',
    research_identity: { run_id: runId, report_id: 'synthetic-report', snapshot_id: 'synthetic-snapshot', trade_date: '2026-10-21' },
  } };
}

function timerHarness() {
  let nextId = 0;
  const timeouts = new Map();
  const intervals = new Map();
  const windowListeners = new Map();
  const documentListeners = new Map();
  const document = { visibilityState: 'visible' };
  const browser = {
    setTimeout(callback, delay) {
      const id = ++nextId;
      timeouts.set(id, { callback, delay });
      return id;
    },
    clearTimeout(id) { timeouts.delete(id); },
    setInterval(callback, delay) {
      const id = ++nextId;
      intervals.set(id, { callback, delay });
      return id;
    },
    clearInterval(id) { intervals.delete(id); },
    addEventListener(name, callback) {
      const callbacks = windowListeners.get(name) ?? new Set();
      callbacks.add(callback); windowListeners.set(name, callbacks);
    },
    removeEventListener(name, callback) { windowListeners.get(name)?.delete(callback); },
  };
  document.addEventListener = (name, callback) => {
    const callbacks = documentListeners.get(name) ?? new Set();
    callbacks.add(callback); documentListeners.set(name, callbacks);
  };
  document.removeEventListener = (name, callback) => documentListeners.get(name)?.delete(callback);
  const activeTimeouts = () => [...timeouts.entries()].map(([id, timer]) => ({ id, ...timer }));
  const runNextTimeout = () => {
    const next = activeTimeouts()[0];
    assert.ok(next, 'expected one scheduled timeout');
    timeouts.delete(next.id);
    next.callback();
    return next;
  };
  const emitWindow = (name) => { for (const callback of windowListeners.get(name) ?? []) callback(); };
  const emitDocument = (name) => { for (const callback of documentListeners.get(name) ?? []) callback(); };
  return { browser, document, activeTimeouts, runNextTimeout, emitWindow, emitDocument, intervals };
}

await cases([
  ['S1-T01', async () => {
    for (const status of ['accepted', 'held']) {
      const data = await liveModel(liveRaw(status));
      const current = pageMarkup(data, 'current'), daily = pageMarkup(data, 'daily');
      assert.doesNotMatch(pageMarkup(data, 'current', { drawerOpen: false }), /live-strategy-active-plan/);
      assert.match(current, /场景已经触发/); assert.match(current, /live-strategy-active-plan/);
      assert.match(daily, /live-strategy-scenario-active/); assert.match(daily, /当前场景：<b>多头/);
      assert.doesNotMatch(current + daily, /当前：暂停参考/);
      assert.equal(data.strategy_status, 'TRIGGERED'); assert.equal(data.setups[0].status, 'triggered');
    }
  }],
  ['S1-live-visual-copy', async () => {
    const raw = liveRaw();
    raw.setups[0].targets = [{ label: 'TP1', price: 101.8, source_role: null }];
    raw.setups[0].risk_reward = { tp1: 1.8, tp2: null, tp3: null };
    raw.setups[0].trigger_conditions = ['backend_future_condition'];
    raw.setups[0].confirmation_conditions = ['模拟确认条件'];
    const html = pageMarkup(await liveModel(raw), 'current');
    assert.match(text(html), /风险回报比 1:1\.80/);
    assert.match(text(html), /未提供：TP2、TP3/);
    assert.match(text(html), /条件说明待核验/);
    assert.match(html, /技术值：backend_future_condition/);
    assert.doesNotMatch(text(html), /中文说明缺口|TP1 1\.80|后端失效位/);
  }],
  // Original P0 regression: copied with the harness to ec5dd0b7, this fails
  // because the real daily page passes dataBlocked=false for an invalid head.
  ['S1-T02', async () => {
    const data = await liveModel(liveRaw('invalid'));
    const daily = pageMarkup(data, 'daily');
    noActive(daily);
    for (const view of ['current', 'daily']) {
      const html = pageMarkup(data, view); noActive(html);
      assert.match(text(html), /当前：暂停参考/); assert.match(text(html), /黄金日结基线已失效，核验失败/);
      assert.match(text(html), /响应当时：已触发/);
    }
    assert.equal(data.strategy_status, 'TRIGGERED', 'display must not erase backend history');
  }],
  ['S1-T03', async () => {
    const missing = liveRaw(); delete missing.data_quality.gold_baseline;
    const noLineage = liveRaw(); noLineage.data_quality.gold_baseline.lineage_verified = false;
    const noDirection = liveRaw(); noDirection.data_quality.gold_baseline.direction = 'none';
    for (const raw of [missing, noLineage, noDirection]) {
      const data = await liveModel(raw);
      for (const view of ['current', 'daily']) {
        const html = pageMarkup(data, view); noActive(html);
        assert.match(text(html), /缺失或未核验，等待核验/); assert.doesNotMatch(text(html), /基线已失效/);
      }
    }
  }],
  ['S1-T04', async () => {
    const unavailable = liveRaw(); unavailable.live_market.status = 'unavailable';
    const noPrice = liveRaw(); unavailable.live_market.price = null; noPrice.live_market.price = null;
    const partial = liveRaw(); partial.status = 'partial';
    const noData = liveRaw(); noData.feasibility.data_ready = false;
    const conflict = liveRaw(); conflict.result_identity.relationship.status = 'different_result';
    const unknown = liveRaw(); unknown.result_identity.relationship.status = 'unverified';
    const noIdentity = liveRaw(); delete noIdentity.result_identity;
    for (const raw of [unavailable, noPrice, partial, noData, conflict, unknown, noIdentity]) {
      const data = await liveModel(raw);
      for (const view of ['current', 'daily']) {
        const html = pageMarkup(data, view); noActive(html); assert.match(text(html), /暂停参考/);
        assert.match(text(html), raw === conflict ? /结果身份不匹配/ : raw === unknown || raw === noIdentity ? /结果身份未核验/ : /行情数据不可用/);
      }
    }
  }],
  ['S1-T05', async () => {
    const data = await liveModel();
    for (const request of [{ isLoading: true }, { error: new Error('模拟刷新失败') }]) {
      for (const view of ['current', 'daily']) {
        const html = pageMarkup(data, view, request); noActive(html);
        assert.match(text(html), /上次成功结果供复盘/); assert.match(text(html), /响应当时：已触发/);
        assert.match(text(html), request.isLoading ? /正在刷新/ : /刷新失败/);
      }
    }
  }],
  ['S1-T06', async () => {
    for (const raw of [liveRaw('invalid'), { ...liveRaw(), result_identity: null }]) {
      const data = await liveModel(raw);
      const reasons = ['current', 'daily', 'current', 'daily'].map(view => reasonOf(pageMarkup(data, view)));
      assert.ok(reasons[0]); assert.equal(new Set(reasons).size, 1, 'views must project the same current qualification reason');
    }
    const partialIdentity = liveRaw();
    partialIdentity.result_identity.subject.verification_status = 'unverified';
    const partialMarkup = pageMarkup(await liveModel(partialIdentity), 'current');
    noActive(partialMarkup);
    const summaryStart = partialMarkup.indexOf('aria-label="研究身份关系"');
    const summary = partialMarkup.slice(summaryStart, partialMarkup.indexOf('</div>', summaryStart));
    assert.match(summary, /待核验/);
    assert.doesNotMatch(summary, /同一有效基线/);
    for (const raw of [liveRaw('invalid'), liveRaw()]) {
      raw.data_quality.gold_baseline.lineage_verified = false;
      const markup = pageMarkup(await liveModel(raw), 'current');
      const start = markup.indexOf('aria-label="研究身份关系"');
      const baselineSummary = markup.slice(start, markup.indexOf('</div>', start));
      assert.doesNotMatch(baselineSummary, /同一有效基线/, 'identity metadata alone must not validate the independent Gold baseline');
      assert.match(baselineSummary, /待核验/);
    }
  }],
  ['S1-T07', async () => {
    const requests = [];
    const runner = hookRunner('@/hooks/useLiveStrategy', 'useLiveStrategy', { '@/adapters/liveStrategy': { fetchLiveStrategy() {
      const d = deferred(); requests.push(d); return d.promise;
    } } });
    runner.render('XAUUSD'); runner.flush(); requests[0].resolve(await liveModel(liveRaw('invalid'))); await tick();
    let state = runner.flush(); noActive(pageMarkup(state.data, 'daily', state));
    state.refetch(); state = runner.flush(); noActive(pageMarkup(state.data, 'daily', state));
    assert.equal(state.isLoading, true);
    const next = liveRaw('held'); next.strategy_id = 'new-qualified'; next.setups[0].setup_id = 'new-setup'; next.setups[0].entry_zone = [321, 322];
    requests[1].resolve(await liveModel(next)); await tick(); state = runner.flush();
    const html = pageMarkup(state.data, 'daily', state); assert.match(html, /live-strategy-scenario-active/); assert.match(text(html), /321\.00/);
    assert.doesNotMatch(text(html), /100\.10|暂停参考/); runner.unmount();
  }],
  ['S1-T08', async () => {
    const data = await liveModel(liveRaw('invalid'));
    const history = pageMarkup(data, 'history'); assert.match(text(history), /总样本 3/);
    const evaluation = pageMarkup(data, 'evaluation'); assert.match(text(evaluation), /以下表现不能直接称为当前策略表现/);
    assert.doesNotMatch(evaluation, /live-strategy-active-plan|live-strategy-scenario-active/);
    for (const view of ['current', 'daily', 'history', 'evaluation', 'evidence']) {
      const html = pageMarkup(data, view);
      for (const label of ['当前策略', '日度研究', '策略历史', '表现评估', '数据证据']) assert.ok(html.includes(label));
    }
  }],
  ['S1-detail-state', async () => {
    const data = await liveModel();
    for (const overrides of [{ isDetailLoading: true }, { detailError: new Error('身份核验失败') }]) {
      const daily = pageMarkup(data, 'daily', {}, overrides), evidence = pageMarkup(data, 'evidence', {}, overrides);
      assert.doesNotMatch(daily, /模拟日度 latest/); assert.doesNotMatch(evidence, /结构化链路详情/);
      assert.match(text(daily), overrides.isDetailLoading ? /正在加载所选策略详情/ : /重试所选记录/);
    }
  }],
  ['S1-live-daily-independent', async () => {
    const data = await liveModel();
    const html = pageMarkup(data, 'current', {}, { data: null, isLoading: false, isError: true, error: new Error('日度读取失败') });
    assert.match(text(html), /当前策略/);
    assert.match(text(html), /黄金价格结构/);
    assert.doesNotMatch(text(html), /策略页面加载失败/);
  }],
  ['S1-live-non-gold-current-keeps-navigation', async () => {
    const html = pageMarkup(null, 'current', { selectedAsset: 'BTCUSD' });
    assert.match(text(html), /该资产暂无实时策略读模型/);
    for (const label of ['当前策略', '日度研究', '策略历史', '表现评估', '数据证据']) assert.ok(html.includes(label));
    assert.doesNotMatch(text(html), /策略页面加载失败/);
  }],
  ['S1-daily-error-keeps-navigation', async () => {
    const html = pageMarkup(null, 'daily', {}, { data: null, isLoading: false, isError: true, error: new Error('日度读取失败') });
    assert.match(text(html), /策略决策台加载失败/);
    for (const label of ['当前策略', '日度研究', '策略历史', '表现评估', '数据证据']) assert.ok(html.includes(label));
  }],
  ['S1-live-initial-retry', async () => {
    const html = pageMarkup(null, 'current', { isLoading: false, error: new Error('live 读取失败') });
    assert.match(text(html), /当前策略不可用/);
    assert.match(text(html), /重新读取已入库结果/);
  }],
  ['S1-live-refresh-dedupe-and-force', async () => {
    const requests = [];
    const browser = { setInterval: () => 1, clearInterval() {}, setTimeout: () => 2, clearTimeout() {}, addEventListener() {}, removeEventListener() {} };
    const runner = hookRunner('@/hooks/useLiveStrategy', 'useLiveStrategy', {
      '@/adapters/liveStrategy': { fetchLiveStrategy() { const d = deferred(); requests.push(d); return d.promise; } },
    }, { window: browser });
    runner.render('XAUUSD'); runner.flush();
    assert.equal(requests.length, 1);
    const initial = await liveModel(); requests[0].resolve(initial); await tick();
    let state = runner.flush();
    state.refetch(); state.refetch(); runner.flush();
    assert.equal(requests.length, 2, 'duplicate manual refreshes must share one request');
    const beforeForce = requests[1];
    state.forceRefetch(); runner.flush();
    assert.equal(requests.length, 3, 'forced post-run read must bypass an older in-flight request');
    const next = await liveModel(); next.strategy_id = 'new-run-result';
    requests[2].resolve(next); await tick(); state = runner.flush();
    beforeForce.resolve(initial); await tick(); state = runner.flush();
    assert.equal(state.data.strategy_id, 'new-run-result', 'late pre-run response must not overwrite the forced reread');

    state.forceRefetch({ accept: candidate => candidate.strategy_id === 'verified-run' }); runner.flush();
    const unverified = await liveModel(); unverified.strategy_id = 'unverified-run';
    requests[3].resolve(unverified); await tick(); state = runner.flush();
    assert.equal(state.data.strategy_id, 'new-run-result', 'identity rejection must preserve the last accepted result');
    assert.equal(state.isError, true, 'a rejected identity must leave the retained result unavailable');
    assert.match(state.error.message, /身份未通过核验/);
    noActive(pageMarkup(state.data, 'current', state));
    state.forceRefetch({ accept: candidate => candidate.strategy_id === 'verified-run' }); runner.flush();
    const verified = await liveModel(); verified.strategy_id = 'verified-run';
    requests[4].resolve(verified); await tick(); state = runner.flush();
    assert.equal(state.data.strategy_id, 'verified-run', 'matching identity may replace the visible result');
    assert.equal(state.error, null, 'a verified replacement clears the identity failure');
    runner.unmount();
  }],
  ['S1-live-post-analysis-reread', async () => {
    const stale = workspaceFixture('previous-run');
    const current = workspaceFixture('synthetic-run');
    const matchingLive = await liveModel();
    // The completed comprehensive research R and the live strategy's formal
    // daily-close baseline G are intentionally different identities here.
    matchingLive.result_identity.subject.run_id = 'baseline-G';
    matchingLive.result_identity.subject.result_id = 'baseline-result-G';
    matchingLive.result_identity.effective_baseline.run_id = 'baseline-G';
    matchingLive.result_identity.effective_baseline.result_id = 'baseline-result-G';
    const mismatchedLive = structuredClone(matchingLive);
    mismatchedLive.result_identity.relationship.status = 'different_result';
    let completed;
    let workspaceReads = 0;
    let forcedReads = 0;
    const result = pageMarkup(await liveModel(), 'current', {
      captureCompleted: callback => { completed = callback; },
      fetchGoldWorkspace: async options => {
        assert.equal(options.force, true, 'post-analysis workspace reads must bypass the old in-flight request');
        workspaceReads += 1;
        return workspaceReads === 1 ? stale : current;
      },
      forceRefetch: async options => {
        forcedReads += 1;
        assert.equal(await options.accept(mismatchedLive), false, 'an untrusted live identity must not replace the retained result');
        const invalidBaseline = structuredClone(matchingLive);
        invalidBaseline.data_quality.gold_baseline.status = 'invalid';
        assert.equal(await options.accept(invalidBaseline), false, 'verified relationship metadata cannot override an invalid Gold baseline');
        assert.equal(await options.accept(matchingLive), true, 'matching effective identity must be accepted');
        return matchingLive;
      },
    });
    assert.match(text(result), /当前策略/);
    assert.equal(typeof completed, 'function', 'analysis completion callback must be wired from the page');
    assert.equal(await completed('synthetic-run'), true, 'a delayed workspace projection should succeed on the bounded retry');
    assert.equal(workspaceReads, 2);
    assert.equal(forcedReads, 1);

    let failedCompleted;
    let failedReads = 0;
    let unexpectedLiveRead = false;
    pageMarkup(await liveModel(), 'current', {
      captureCompleted: callback => { failedCompleted = callback; },
      fetchGoldWorkspace: async options => {
        assert.equal(options.force, true);
        failedReads += 1;
        return stale;
      },
      forceRefetch: async () => { unexpectedLiveRead = true; return matchingLive; },
    });
    assert.equal(await failedCompleted('synthetic-run'), false, 'persistent identity mismatch must report explicit failure');
    assert.equal(failedReads, 2, 'workspace reread must be bounded');
    assert.equal(unexpectedLiveRead, false, 'live result must not be replaced after persistent workspace mismatch');
  }],
  ['S1-live-refresh-failure-preserves-and-downgrades', async () => {
    const requests = [];
    const clock = timerHarness();
    const runner = hookRunner('@/hooks/useLiveStrategy', 'useLiveStrategy', {
      '@/adapters/liveStrategy': { fetchLiveStrategy() { const d = deferred(); requests.push(d); return d.promise; } },
    }, { window: clock.browser, document: clock.document });
    runner.render('XAUUSD'); runner.flush();
    const accepted = await liveModel(); requests[0].resolve(accepted); await tick();
    let state = runner.flush();
    const previousId = state.data.strategy_id;
    state.refetch(); runner.flush();
    requests[1].reject(new Error('模拟刷新失败')); await tick();
    state = runner.flush();
    assert.equal(state.data.strategy_id, previousId, 'a failed refresh must keep the last accepted result visible');
    assert.equal(state.error?.message, '模拟刷新失败');
    const trust = loader()('@/components/strategy/liveStrategyTrust');
    const trustState = trust.getLiveStrategyTrustState({ isLoading: state.isLoading, error: state.error });
    const qualification = trust.getLiveStrategyQualification(state.data, trustState, true, Date.now());
    assert.equal(trustState, 'unavailable');
    assert.equal(qualification.blocked, true, 'a retained result must lose current qualification after refresh failure');
    assert.match(qualification.reason, /刷新失败/);
    assert.equal(clock.activeTimeouts().length, 1);
    assert.equal(clock.activeTimeouts()[0].delay, 60_000, 'first failure must back off to 60 seconds');
    runner.unmount();
  }],
  ['S1-live-hidden-focus-and-backoff-timers', async () => {
    const requests = [];
    const clock = timerHarness();
    const runner = hookRunner('@/hooks/useLiveStrategy', 'useLiveStrategy', {
      '@/adapters/liveStrategy': { fetchLiveStrategy() { const d = deferred(); requests.push(d); return d.promise; } },
    }, { window: clock.browser, document: clock.document });
    runner.render('XAUUSD'); runner.flush();
    requests[0].resolve(await liveModel()); await tick();
    runner.flush();
    assert.equal(clock.activeTimeouts()[0].delay, 30_000);

    clock.document.visibilityState = 'hidden';
    clock.emitDocument('visibilitychange');
    runner.flush();
    clock.runNextTimeout(); runner.flush();
    assert.equal(requests.length, 1, 'a hidden tab must not start the scheduled poll');

    clock.document.visibilityState = 'visible';
    clock.emitDocument('visibilitychange');
    runner.flush();
    assert.equal(requests.length, 2, 'returning to a visible tab must refresh once');
    clock.emitWindow('focus');
    runner.flush();
    assert.equal(requests.length, 2, 'focus and visibility refreshes must share the in-flight request');
    requests[1].resolve(await liveModel()); await tick();
    runner.flush();
    assert.equal(clock.activeTimeouts()[0].delay, 30_000);
    runner.unmount();
    assert.equal(clock.intervals.size, 0, 'unmount must clear the freshness timer');

    const retryRequests = [];
    const retryClock = timerHarness();
    const retryRunner = hookRunner('@/hooks/useLiveStrategy', 'useLiveStrategy', {
      '@/adapters/liveStrategy': { fetchLiveStrategy() { const d = deferred(); retryRequests.push(d); return d.promise; } },
    }, { window: retryClock.browser, document: retryClock.document });
    retryRunner.render('XAUUSD'); retryRunner.flush();
    retryRequests[0].reject(new Error('第一次失败')); await tick();
    retryRunner.flush();
    assert.equal(retryClock.activeTimeouts()[0].delay, 60_000);
    retryClock.runNextTimeout(); retryRunner.flush();
    assert.equal(retryRequests.length, 2);
    retryRequests[1].reject(new Error('第二次失败')); await tick();
    retryRunner.flush();
    assert.equal(retryClock.activeTimeouts()[0].delay, 120_000, 'repeated failures must increase the retry delay');
    retryRunner.unmount();
  }],
  ['S1-live-freshness-gate', async () => {
    const trust = loader()('@/components/strategy/liveStrategyTrust');
    const data = await liveModel();
    data.updated_at = '2026-10-21T00:00:00Z';
    data.live_market.timestamps.canonical_closed_at = '2026-10-21T00:00:00Z';
    data.data_quality.canonical_candle = { ready: true, status: 'available', freshness_seconds: 30, closed_at: '2026-10-21T00:00:00Z' };
    assert.equal(trust.isLiveStrategyFresh(data, Date.parse('2026-10-21T00:09:00Z')), true);
    assert.equal(trust.isLiveStrategyFresh(data, Date.parse('2026-10-21T00:11:00Z')), false);
    const expiredQualification = trust.getLiveStrategyQualification(
      data,
      'current',
      true,
      Date.parse('2026-10-21T00:11:00Z'),
    );
    assert.equal(expiredQualification.blocked, true);
    assert.match(expiredQualification.reason, /超过有效截止时间/);

    const explicit = await liveModel();
    delete explicit.data_quality.canonical_candle;
    explicit.data_quality.valid_until = '2026-10-21T00:10:00Z';
    assert.equal(trust.isLiveStrategyFresh(explicit, Date.parse('2026-10-21T00:09:00Z')), true, 'explicit validity may be read without the nested gate');
    assert.equal(trust.isLiveStrategyFresh(explicit, Date.parse('2026-10-21T00:11:00Z')), false);

    const missing = await liveModel();
    delete missing.data_quality.canonical_candle;
    delete missing.data_quality.valid_until;
    assert.equal(trust.isLiveStrategyFresh(missing, Date.now()), false, 'missing temporal evidence must fail closed');

    const offsetless = await liveModel();
    offsetless.data_quality.canonical_candle.closed_at = '2026-10-21T00:00:00';
    assert.equal(trust.isLiveStrategyFresh(offsetless, Date.parse('2026-10-21T00:09:00Z')), false, 'offset-less timestamps must not inherit browser timezone');
  }],
]);
