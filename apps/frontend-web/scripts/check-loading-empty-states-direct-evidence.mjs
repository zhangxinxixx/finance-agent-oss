import assert from 'node:assert/strict';
import { React, renderToStaticMarkup, loader, liveRaw, liveModel, overview } from './strategy-test-harness.mjs';

console.log('--- DIRECT EVIDENCE VERIFICATION FOR ISSUE #146 ---');

// ============================================================================
// BRANCH 1: Strategy initial loading state (data=null && isLoading=true)
// Must display loading message, MUST NOT display identity missing warnings.
// ============================================================================
{
  const daily = {
    data: overview(), isLoading: false, isError: false, error: null,
    selectedStrategyCardId: 'latest', isDetailLoading: false, detailError: null,
    isTraceLoading: false, traceError: null, assetOptions: [], selectStrategyCard() {}, refetch() {},
  };
  const react = {
    ...React,
    useState(initial) {
      if (initial === 'XAUUSD') return ['XAUUSD', () => {}];
      if (initial === 'short' || initial === 'current') return ['current', () => {}];
      return React.useState(initial);
    },
  };
  const load = loader({
    react,
    '@/adapters/apiClient': { ApiError: class ApiError extends Error {}, fetchJson() { throw new Error('Unexpected session request'); } },
    'react-router-dom': { useLocation: () => ({ state: null }) },
    '@/hooks/useIntradayPlan': { useIntradayPlan: () => ({ isPending: true }) },
    '@/hooks/useLiveStrategy': {
      useLiveStrategy: () => ({
        data: null,
        isLoading: true,
        error: null,
        refetch() {},
      }),
    },
    '@/hooks/useGoldAnalysisRefresh': {
      useGoldAnalysisRefresh: () => ({
        phase: 'idle', message: '', task: null, taskId: null, lookupError: false, busy: false, start() {}, clearUncertain() {},
      }),
    },
    '@/adapters/goldWorkspace': { fetchGoldWorkspace: async () => ({ research: { run_id: 'test-run', status: 'available' } }) },
    '@/hooks/useStrategy': { useStrategy: () => daily },
    '@/hooks/useStrategyPageState': {
      DEFAULT_STRATEGY_ASSET: 'XAUUSD',
      STRATEGY_WINDOW_TABS: [{ value: 'all', label: '全部' }],
      useStrategyPageState: () => ({
        selectedWindow: 'all', setSelectedWindow() {}, setSelectedRegime() {}, assetTabs: [], regimeTabs: [], activeRegime: 'all',
        selectedAssetSummary: null, visibleHistory: daily.data?.history ?? [], selectedWindowLabel: '全部', selectedRegimeLabel: '全部',
      }),
    },
    '@/hooks/useShadowEvaluation': { useLatestShadowEvaluation: () => ({ data: null, isLoading: false, isUnavailable: true, error: null, refetch() {} }) },
    '@/hooks/useShadowEvaluationHistory': { useShadowEvaluationHistory: () => ({ data: null, isLoading: false, isUnavailable: true, error: null, refetch() {} }) },
  });

  const { StrategyPage } = load('@/pages/StrategyPage');
  const html = renderToStaticMarkup(React.createElement(StrategyPage));

  assert.match(html, /正在读取日内计划/, 'Current tab must reflect its own pending plan');
  const { LiveStrategyWorkspace } = load('@/components/strategy/LiveStrategyWorkspace');
  const pending = renderToStaticMarkup(React.createElement(LiveStrategyWorkspace, { data: null, isLoading: true }));
  assert.match(pending, /正在读取策略与研究依据/);
  assert.doesNotMatch(pending, /研究身份无法核验|策略身份未提供|研究截止时间未提供|当前策略数据不可用/);
  assert.doesNotMatch(html, /研究身份无法核验/, 'Branch 1: initial loading must NOT display premature identity failure "研究身份无法核验"');
  assert.doesNotMatch(html, /策略身份未提供/, 'Branch 1: initial loading must NOT display "策略身份未提供"');
  assert.doesNotMatch(html, /研究截止时间未提供/, 'Branch 1: initial loading must NOT display "研究截止时间未提供"');
  assert.doesNotMatch(html, /当前策略数据不可用/, 'Branch 1: initial loading must NOT state data is unavailable while request is still pending');

  console.log('✓ Branch 1 PASSED: Strategy initial loading suppresses identity warnings and shows reading state.');
}

// ============================================================================
// BRANCH 2: Macro history initial loading state (history=null && historyLoading=true)
// Must show facet-level loading, MUST NOT show empty state, MUST NOT duplicate outer loading.
// ============================================================================
{
  const load = loader({
    'react-router-dom': { Link: ({ to, children, ...props }) => React.createElement('a', { href: to, ...props }, children) },
    '@/adapters/apiClient': { fetchJson() { throw new Error('network forbidden'); } },
  });
  const { WorkbenchEvidenceCharts } = load('@/components/gold-workspace/WorkbenchEvidenceCharts');
  const { normalizeGoldWorkspace } = load('@/adapters/goldWorkspace');

  const validWorkspaceRaw = {
    schema_version: 'gold_workspace.v1',
    generated_at: '2026-10-20T12:00:00Z',
    status: 'partial',
    price: { key: 'XAUUSD', value: 2700, unit: 'USD/oz', change: 10, change_unit: 'USD/oz', change_window: '1d', status: 'recent', observed_at: '2026-10-20T12:00:00Z' },
    factors: [
      { key: 'US02Y', label: '两年收益率', value: 4.1, unit: '%', change: 0, change_unit: 'bp', change_window: '1d', status: 'recent', source: 'FRED', observed_at: '2026-10-20T12:00:00Z' },
      { key: 'US10Y', label: '十年收益率', value: 4.3, unit: '%', change: 0, change_unit: 'bp', change_window: '1d', status: 'recent', source: 'Treasury', observed_at: '2026-10-20T12:00:00Z' },
    ],
    research: {
      status: 'available',
      topics: [
        {
          key: 'rates_dollar',
          title: '利率与美元',
          summary: '国债收益率与美元流动性走势',
          condition: '名义利率平稳',
          as_of: '2026-10-20',
          relevance: 'high',
          direction: 'neutral',
        },
      ],
    },
    cme_structure: {},
  };

  const evidencePendingHistory = {
    history: { data: null, isLoading: true, error: null },
    cme: { data: null, isLoading: false, error: null },
    fedwatch: { data: null, isLoading: false, error: null, history: { data: null, isLoading: false, error: null } },
    calendar: { data: null, isLoading: false, error: null },
    refetch: () => undefined,
  };

  const workspaceData = normalizeGoldWorkspace(validWorkspaceRaw);

  const htmlPending = renderToStaticMarkup(React.createElement(WorkbenchEvidenceCharts, {
    topicKey: 'rates-dollar',
    data: workspaceData,
    reviewOnly: false,
    evidence: evidencePendingHistory,
    workspaceLoading: false,
    workspaceError: null,
  }));

  assert.match(htmlPending, /<strong>宏观分面读取中<\/strong>/, 'Branch 2: macro history pending must render facet-level loading state');
  assert.match(htmlPending, /正在读取美元、实际利率与通胀预期历史走势/, 'Branch 2: macro history pending must explain reading macro facets');
  assert.doesNotMatch(htmlPending, /历史分面尚未返回，当前读数不会补造走势/, 'Branch 2: macro history pending must NOT show premature empty state');
  assert.doesNotMatch(htmlPending, /正在读取宏观历史…/, 'Branch 2: outer duplicate loading prompt must be removed');

  // Verify that once loading finishes with no history, empty state is displayed properly:
  const evidenceEmptyHistory = {
    ...evidencePendingHistory,
    history: { data: null, isLoading: false, error: null },
  };
  const htmlEmpty = renderToStaticMarkup(React.createElement(WorkbenchEvidenceCharts, {
    topicKey: 'rates-dollar',
    data: workspaceData,
    reviewOnly: false,
    evidence: evidenceEmptyHistory,
    workspaceLoading: false,
    workspaceError: null,
  }));
  assert.match(htmlEmpty, /历史分面尚未返回，当前读数不会补造走势/, 'Branch 2: settled empty history must render empty state');
  assert.doesNotMatch(htmlEmpty, /宏观分面读取中/, 'Branch 2: settled empty history must not show loading state');

  console.log('✓ Branch 2 PASSED: Macro history pending displays facet loading without empty state or duplicate banner.');
}

// ============================================================================
// BRANCH 3: CME Options empty state (isEmpty=true)
// Must show accurate empty title (with date if selected) and retain structured error_reason.
// ============================================================================
{
  function renderEmptyCME(selectedDate) {
    const settled = { isLoading: false, isRefreshing: false, isError: false, error: null, refetch() {} };
    const load = loader({
      'react-router-dom': { useLocation: () => ({ state: null }), useNavigate: () => () => {}, useSearchParams: () => [new URLSearchParams(), () => {}], Link: ({ to, children, ...props }) => React.createElement('a', { href: to, ...props }, children) },
      '@/adapters/apiClient': { fetchJson() { throw new Error('network forbidden'); } },
      '../hooks/useCMEQuality': { useCMEQuality: () => ({ ...settled, data: null }) },
      '../hooks/useCMEOptionsPageData': { useCMEOptionsPageData: () => ({
        selectedDate, availableDates: selectedDate ? [selectedDate] : [], datesError: null,
        isDatesLoading: false, setSelectedDate() {}, refreshCME() {},
        snapshotState: { ...settled, data: { has_data: false, source: 'unavailable',
          error_reason: 'CME 结算尚未公布，正在等待清算所发布最终 Bulletin。' } },
        decisionState: { ...settled, data: null },
      }) },
    });
    return renderToStaticMarkup(React.createElement(load('@/pages/CMEOptionsPage').CMEOptionsPage));
  }

  const html = renderEmptyCME('2026-10-21');
  assert.match(html, /所选交易日（2026-10-21）暂无可展示的期权结果/, 'Branch 3: empty CME state with selected date must show specific date title');
  assert.match(html, /CME 结算尚未公布，正在等待清算所发布最终 Bulletin/, 'Branch 3: must retain and display specific error_reason');
  assert.doesNotMatch(html, /期权数据接口不可用/, 'Branch 3: must NOT mislabel empty result as "期权数据接口不可用"');

  const htmlNoDate = renderEmptyCME(undefined);
  assert.match(htmlNoDate, /当前暂无可展示的期权结果/, 'Branch 3: empty CME state without selected date shows generic "当前暂无可展示的期权结果"');
  assert.doesNotMatch(htmlNoDate, /期权数据接口不可用/, 'Branch 3: generic empty must NOT say "期权数据接口不可用"');

  console.log('✓ Branch 3 PASSED: CME empty state renders accurate date/generic title and preserves error_reason.');
}

console.log('ALL 3 BRANCH DIRECT EVIDENCE CHECKS PASSED.');
