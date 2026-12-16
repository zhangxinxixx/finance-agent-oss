// Execute the real hook, adapters, and consumer renderers. Only transport and
// the hook scheduler are isolated; these fixtures have no financial meaning.
import assert from 'node:assert/strict';
import { QueryClient } from '@tanstack/react-query';
import { React, renderToStaticMarkup, loader, hookRunner, deferred, tick } from './strategy-test-harness.mjs';
import { reportFixture } from './report-qualification-fixtures.mjs';

const index = id => ({ asset: 'XAUUSD', reports: id ? [reportFixture(id)] : [] });
const dates = day => ({ asset: 'XAUUSD', dates: day ? [{ trade_date: day, modules: [] }] : [], total_dates: day ? 1 : 0 });
const error = part => new Error(`${part} 503`);
function setup(options) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
  let now = '2030-01-01T00:00:00Z';
  class ClockDate extends Date { constructor(...args) { super(...(args.length ? args : [now])); } }
  const requests = { index: [], dates: [] };
  const adapters = loader({ '@/adapters/apiClient': { fetchJson(path) {
    assert.ok(['/api/reports/index', '/api/reports/dates'].includes(path));
    const request = deferred(); requests[path.endsWith('index') ? 'index' : 'dates'].push(request);
    return request.promise;
  } } })('@/adapters/reports');
  const mount = () => {
    const runner = hookRunner('@/hooks/useReports', 'useReports', { '@/adapters/reports': adapters }, { Date: ClockDate }, client);
    runner.render(options); runner.flush(); return runner;
  };
  const runner = mount();
  return { client, requests, runner, mount, time(value) { now = value; },
    async finish(part, value, fail = false) {
      requests[part].at(-1)[fail ? 'reject' : 'resolve'](value); await tick(); return runner.flush();
    },
    refresh() { runner.flush().refetch(); return runner.flush(); },
  };
}
const ids = state => Array.from(state.indexItems, item => item.report_id);
const hasTime = value => assert.ok(typeof value === 'string' && !Number.isNaN(Date.parse(value)));
const entries = [
  ['hidden-report-panel-skips-index-and-refresh', async () => {
    const s = setup({ enabled: false, includeDates: false });
    assert.equal(s.refresh().indexLoading, false);
    assert.equal(s.requests.index.length, 0);
    s.runner.render({ enabled: true, includeDates: false }); s.runner.flush();
    assert.equal(s.requests.index.length, 1);
    assert.deepEqual(ids(await s.finish('index', index('A'))), ['A']);
    assert.equal(s.requests.dates.length, 0);
    s.runner.unmount();
  }],
  ['index-only-consumers-skip-dates-even-on-explicit-refresh', async () => {
    const s = setup({ includeDates: false });
    await s.finish('index', index('A')); s.refresh();
    assert.equal(s.requests.index.length, 2); assert.equal(s.requests.dates.length, 0);
    assert.equal(s.runner.flush().datesLoading, false);
  }],
  ['report-center-prioritizes-list-and-restores-it-on-return', async () => {
    const s = setup({ prioritizeIndex: true });
    assert.equal(s.requests.index.length, 1); assert.equal(s.requests.dates.length, 0);
    const first = await s.finish('index', index('A'));
    assert.equal(s.requests.dates.length, 1);
    await s.finish('dates', dates('2026-10-13'));
    s.runner.unmount();
    const other = s.mount();
    assert.equal(s.requests.index.length, 1); assert.equal(s.requests.dates.length, 1);
    assert.deepEqual(ids(other.flush()), ['A']); assert.equal(other.flush().indexReadAt, first.indexReadAt);
    assert.equal(other.flush().indexLoading, false);
    other.unmount();
    await s.client.invalidateQueries({ queryKey: ['reports'] });
    const stale = s.mount();
    assert.equal(s.requests.index.length, 2); assert.deepEqual(ids(stale.flush()), ['A']);
    assert.equal(stale.flush().indexLoading, true);
    s.requests.index[1].reject(error('index')); await tick();
    assert.equal(stale.flush().indexError.message, 'index 503'); assert.deepEqual(ids(stale.flush()), ['A']);
    assert.equal(s.requests.dates.length, 2);
  }],
  ['report-center-notifications-load-today-only-and-keep-shanghai-midnight', async () => {
    const calls = [];
    let poll;
    class ReportDate extends Date { constructor(...args) { super(...(args.length ? args : ['2030-01-01T16:15:00Z'])); } }
    const runner = hookRunner('@/hooks/useReportUpdateNotifications', 'useReportUpdateNotifications', {
      '@/adapters/reports': { async fetchReportsIndex(params) {
        calls.push(params?.todayOnly ?? false);
        return { reports: [reportFixture('yesterday', { generated_at: '2030-01-01T15:59:00Z' }),
          reportFixture('today', { generated_at: '2030-01-01T16:00:00Z' })] };
      } },
    }, { Date: ReportDate, window: { location: { pathname: '/reports' }, setInterval(fn) { poll = fn; }, clearInterval() {} } });
    runner.render(); runner.flush(); await tick();
    assert.deepEqual(Array.from(runner.flush().notifications, n => n.report.report_id), ['today']);
    poll(); await tick(); assert.deepEqual(calls, [true, true]); runner.unmount();
  }],
  ['report-center-revalidates-an-expired-list-without-clearing-it', async () => {
    const s = setup({ prioritizeIndex: true });
    await s.finish('index', index('old')); await s.finish('dates', dates());
    s.runner.unmount();
    const key = ['reports', 'index', { registeredOnly: false }];
    s.client.setQueryData(key, s.client.getQueryData(key), { updatedAt: Date.now() - 31_000 });
    const next = s.mount();
    assert.equal(next.flush().indexLoading, true); assert.deepEqual(ids(next.flush()), ['old']);
    s.requests.index[1].resolve(index('new')); await tick();
    assert.deepEqual(ids(next.flush()), ['new']); assert.equal(s.requests.dates.length, 1);
  }],
  ['index-readable-before-dates-settle', async () => {
    const s = setup(); const state = await s.finish('index', index('A'));
    assert.deepEqual(ids(state), ['A']); assert.equal(state.indexLoading, false);
    assert.equal(state.indexHasLoaded, true); assert.equal(state.datesLoading, true);
    assert.equal(state.datesHasLoaded, false); hasTime(state.indexReadAt); assert.equal(state.datesReadAt, null);
  }],
  ['index-success-dates-failure', async () => {
    const s = setup(); await s.finish('dates', error('dates'), true);
    const state = await s.finish('index', index('A'));
    assert.deepEqual(ids(state), ['A']); assert.equal(state.indexError, null); assert.equal(state.datesError.message, 'dates 503');
  }],
  ['index-failure-dates-success', async () => {
    const s = setup(); await s.finish('index', error('index'), true);
    const state = await s.finish('dates', dates('2026-10-13'));
    assert.deepEqual(ids(state), []); assert.equal(state.indexHasLoaded, false); assert.equal(state.indexReadAt, null);
    assert.equal(state.indexError.message, 'index 503'); assert.equal(state.dates[0].trade_date, '2026-10-13'); hasTime(state.datesReadAt);
  }],
  ['both-success-independent-completion-times', async () => {
    const s = setup(); const first = await s.finish('dates', dates('2026-10-13'));
    assert.equal(first.indexLoading, true); s.time('2030-01-01T00:01:00Z');
    const state = await s.finish('index', index('A'));
    assert.equal(state.indexReadAt, '2030-01-01T00:01:00.000Z'); assert.equal(state.datesReadAt, '2030-01-01T00:00:00.000Z');
    assert.equal(state.indexItems[0].generated_at, '2026-10-13T04:00:00Z');
  }],
  ['both-fail-then-retry', async () => {
    const s = setup(); await s.finish('index', error('index'), true); await s.finish('dates', error('dates'), true);
    s.refresh(); const state = await s.finish('index', index('retry')); await s.finish('dates', dates('2026-10-13'));
    assert.deepEqual(ids(state), ['retry']); assert.equal(state.indexError, null);
    assert.equal(s.requests.index.length, 2); assert.equal(s.requests.dates.length, 2);
  }],
  ['refresh-keeps-data-and-read-times-while-pending', async () => {
    const s = setup(); await s.finish('index', index('A')); await s.finish('dates', dates('2026-10-12'));
    const old = s.runner.flush(); s.time('2030-01-01T01:00:00Z'); const state = s.refresh();
    assert.deepEqual(ids(state), ['A']); assert.equal(state.indexReadAt, old.indexReadAt); assert.equal(state.datesReadAt, old.datesReadAt);
    assert.equal(state.indexLoading, true); assert.equal(state.datesLoading, true);
  }],
  ['refresh-new-index-kept-despite-dates-failure', async () => {
    const s = setup(); await s.finish('index', index('A')); await s.finish('dates', dates('2026-10-12'));
    const before = s.runner.flush(); s.time('2030-01-01T02:00:00Z'); s.refresh();
    const immediate = await s.finish('index', index('B')); assert.deepEqual(ids(immediate), ['B']);
    const state = await s.finish('dates', error('dates'), true);
    assert.deepEqual(ids(state), ['B']); assert.equal(state.dates[0].trade_date, '2026-10-12');
    assert.equal(state.datesReadAt, before.datesReadAt); assert.notEqual(state.indexReadAt, before.indexReadAt);
  }],
  ['refresh-index-failure-keeps-old-index-new-dates', async () => {
    const s = setup(); await s.finish('index', index('A')); await s.finish('dates', dates('2026-10-12'));
    const before = s.runner.flush(); s.time('2030-01-01T03:00:00Z'); s.refresh();
    await s.finish('index', error('index'), true); const state = await s.finish('dates', dates('2026-10-13'));
    assert.deepEqual(ids(state), ['A']); assert.equal(state.indexReadAt, before.indexReadAt);
    assert.notEqual(state.datesReadAt, before.datesReadAt); assert.equal(state.dates[0].trade_date, '2026-10-13');
  }],
  ['successful-empty-is-loaded-without-error', async () => {
    const s = setup(); const state = await s.finish('index', index());
    assert.deepEqual(ids(state), []); assert.equal(state.indexHasLoaded, true); assert.equal(state.indexError, null); hasTime(state.indexReadAt);
  }],
  ['refresh-empty-replaces-old-index', async () => {
    const s = setup(); await s.finish('index', index('A')); await s.finish('dates', dates('2026-10-12')); s.refresh();
    const state = await s.finish('index', index()); assert.deepEqual(ids(state), []);
    assert.deepEqual(Array.from(state.finalReportItems), []); assert.equal(state.indexHasLoaded, true);
  }],
  ['empty-dates-replaces-old-dates', async () => {
    const s = setup(); await s.finish('index', index('A')); await s.finish('dates', dates('2026-10-12')); s.refresh();
    const state = await s.finish('dates', dates()); assert.deepEqual(Array.from(state.dates), []); assert.equal(state.datesHasLoaded, true);
  }],
  ['pending-dates-do-not-block-another-index-refresh', async () => {
    const s = setup(); await s.finish('index', index('A')); s.refresh(); await s.finish('index', index('B'));
    assert.deepEqual(ids(s.runner.flush()), ['B']); assert.equal(s.requests.dates.length, 1);
  }],
  ['rapid-refresh-shares-pending-transport', async () => {
    const s = setup(); s.refresh(); s.refresh(); assert.equal(s.requests.index.length, 1); assert.equal(s.requests.dates.length, 1);
    const state = await s.finish('index', index('A')); assert.deepEqual(ids(state), ['A']);
  }],
  ['obsolete-completion-cannot-change-new-generation-read-time', async () => {
    const s = setup(); s.refresh(); s.time('2030-01-01T04:00:00Z'); await s.finish('index', index('A'));
    s.refresh(); s.time('2030-01-01T05:00:00Z'); await s.finish('index', index('B'));
    const state = s.runner.flush(); assert.deepEqual(ids(state), ['B']); assert.equal(state.indexReadAt, '2030-01-01T05:00:00.000Z');
  }],
  ['unmount-ignores-late-success-and-failure', async () => {
    const s = setup(); s.runner.unmount(); await s.finish('index', index('late')); await s.finish('dates', error('dates'), true);
    assert.equal(s.runner.writesAfterUnmount, 0);
  }],
  ['shared-consumer-unmount-does-not-cancel-another', async () => {
    const s = setup(); const other = s.mount(); s.runner.unmount();
    assert.equal(s.requests.index.length, 1); assert.equal(s.requests.dates.length, 1);
    await s.finish('index', index('shared')); const state = other.flush(); assert.deepEqual(ids(state), ['shared']);
    await s.finish('dates', dates('2026-10-13')); assert.equal(other.flush().dates.length, 1); assert.equal(s.runner.writesAfterUnmount, 0);
  }],
  ...['success', 'failure'].map(outcome => [`obsolete-${outcome}-cannot-overwrite-later-results`, async () => {
    // Deliberately non-coalescing transport to exercise the hook's own guard,
    // independently of the real adapter's in-flight deduplication above.
    const pending = { index: [], dates: [] };
    const request = part => { const item = deferred(); pending[part].push(item); return item.promise; };
    const runner = hookRunner('@/hooks/useReports', 'useReports', { '@/adapters/reports': {
      fetchReportsIndex: () => request('index'), fetchReportsDates: () => request('dates'),
    } }, {}, new QueryClient());
    runner.render(); runner.flush();
    pending.index.shift().resolve(index('initial')); pending.dates.shift().resolve(dates('2026-10-11')); await tick();
    runner.flush().refetch(); runner.flush().refetch();
    pending.index[1].resolve(index('new')); pending.dates[1].resolve(dates('2026-10-13')); await tick();
    const newer = runner.flush();
    if (outcome === 'success') { pending.index[0].resolve(index('old')); pending.dates[0].resolve(dates('2026-10-12')); }
    else { pending.index[0].reject(error('old index')); pending.dates[0].reject(error('old dates')); }
    await tick(); const state = runner.flush();
    assert.deepEqual(ids(state), ['new']); assert.equal(state.dates[0].trade_date, '2026-10-13');
    assert.equal(state.indexError, null); assert.equal(state.datesError, null);
    assert.equal(state.indexReadAt, newer.indexReadAt); assert.equal(state.datesReadAt, newer.datesReadAt);
  }]),
];

const baseState = { asset: 'XAUUSD', dates: [], indexItems: [reportFixture('A')], finalReportItems: [],
  indexLoading: false, indexError: null, indexHasLoaded: true, indexReadAt: '2030-01-01T01:00:00Z',
  datesLoading: false, datesError: null, datesHasLoaded: false, datesReadAt: null, refetch() {} };
function renderPage(state, search = '?q=A') {
  const load = loader({ '@/hooks/useReports': { useReports: () => state }, 'react-router-dom': {
    useNavigate: () => () => {}, useLocation: () => ({ search }), useNavigationType: () => "POP",
    useSearchParams: () => [new URLSearchParams(search), () => {}],
  } }, { window: { matchMedia: () => ({ matches: true }) } });
  return renderToStaticMarkup(React.createElement(load('@/pages/ReportsPage').ReportsPage));
}
entries.push(
  ['page-index-refresh-available-while-auxiliary-dates-load', () => {
    const html = renderPage({ ...baseState, datesLoading: true });
    const refresh = html.match(/<button\b[^>]*>(?:(?!<\/button>)[\s\S])*?刷新索引<\/button>/)?.[0];
    assert.ok(refresh); assert.doesNotMatch(refresh, /\bdisabled\b/);
  }],
  ['page-report-date-summary-uses-displayable-index-not-module-date', () => {
    const report = reportFixture('report-a', { trade_date: '2028-02-07', generated_at: '2030-01-01T01:00:00Z' });
    const html = renderPage({ ...baseState, indexItems: [report], dates: dates('2028-02-12').dates, datesHasLoaded: true,
      datesReadAt: '2030-01-01T00:00:00Z', indexReadAt: '2099-01-01T00:00:00Z' });
    assert.match(html, /索引内最新报告交易日/);
    assert.match(html, /索引内最新报告交易日<\/span><span class="fa-workspace-context-chip-value">2028-02-07<\/span>/);
    assert.match(html, /2028-02-07/);
    assert.doesNotMatch(html, /2028-02-12/);
  }],
  ['report-date-helper-rejects-impossible-dates-and-ignores-non-displayable-types', () => {
    const { dedupeSupportedReports, getLatestReportTradeDate, isValidReportTradeDate } = loader()('@/components/reports/reportsPageModel');
    for (const value of ['', '2028-2-07', '2028-02-30', '2028-13-01', '2027-02-29', '2028-02-07T00:00:00Z', '0000-01-01']) {
      assert.equal(isValidReportTradeDate(value), false, value);
    }
    assert.equal(isValidReportTradeDate('2028-02-29'), true);
    const allReports = dedupeSupportedReports([
      reportFixture('valid', { trade_date: '2028-02-07' }),
      reportFixture('invalid', { trade_date: '2028-02-30' }),
      reportFixture('unsupported', { type: 'unsupported_report', trade_date: '2028-02-12' }),
    ]);
    assert.equal(getLatestReportTradeDate(allReports), '2028-02-07');
  }],
  ['report-date-helper-finds-global-index-maximum-after-dedupe', () => {
    const { dedupeSupportedReports, getLatestReportTradeDate } = loader()('@/components/reports/reportsPageModel');
    const allReports = dedupeSupportedReports([
      reportFixture('later-generated', { trade_date: '2028-02-05', generated_at: '2099-01-01T00:00:00Z' }),
      reportFixture('same-day-a', { trade_date: '2028-02-07', generated_at: '2028-02-07T01:00:00Z' }),
      reportFixture('same-day-b', { trade_date: '2028-02-07', generated_at: '2028-02-07T02:00:00Z' }),
      reportFixture('latest', { trade_date: '2028-02-09', generated_at: '2000-01-01T00:00:00Z' }),
    ]);
    assert.equal(allReports.length, 4);
    assert.equal(getLatestReportTradeDate(allReports), '2028-02-09');
  }],
  ['page-module-date-states-never-change-report-summary', () => {
    const report = reportFixture('A', { trade_date: '2028-02-07' });
    const cases = [
      { name: 'older-success', state: { dates: dates('2028-02-06').dates, datesHasLoaded: true } },
      { name: 'newer-success', state: { dates: dates('2028-02-12').dates, datesHasLoaded: true } },
      { name: 'pending', state: { dates: dates('2028-02-12').dates, datesHasLoaded: true, datesLoading: true } },
      { name: 'failure', state: { dates: dates('2028-02-12').dates, datesHasLoaded: true, datesError: error('dates') } },
    ];
    for (const { name, state } of cases) {
      const html = renderPage({ ...baseState, indexItems: [report], ...state });
      assert.match(html, /索引内最新报告交易日/, name);
      assert.match(html, /2028-02-07/, name);
      assert.doesNotMatch(html, /2028-02-12/, name);
    }
  }],
  ['page-index-initial-states-never-borrow-module-date', () => {
    const pending = renderPage({ ...baseState, indexItems: [], indexHasLoaded: false, indexLoading: true,
      indexReadAt: null, dates: dates('2028-02-12').dates, datesHasLoaded: true });
    assert.match(pending, /正在加载报告索引/); assert.doesNotMatch(pending, /2028-02-12/);
    const failure = renderPage({ ...baseState, indexItems: [], indexHasLoaded: false, indexLoading: false,
      indexReadAt: null, indexError: error('index'), dates: dates('2028-02-12').dates, datesHasLoaded: true });
    assert.match(failure, /报告索引加载失败/); assert.doesNotMatch(failure, /2028-02-12/);
  }],
  ['page-retained-index-labels-previous-summary-during-refresh-or-failure', () => {
    const report = reportFixture('A', { trade_date: '2028-02-07' });
    for (const state of [{ indexLoading: true }, { indexError: error('index') }]) {
      const html = renderPage({ ...baseState, indexItems: [report], ...state });
      assert.match(html, /上次索引内最新报告交易日/); assert.match(html, /2028-02-07/);
    }
  }],
  ['page-successful-empty-or-invalid-index-clears-summary-date', () => {
    const empty = renderPage({ ...baseState, indexItems: [] });
    assert.match(empty, /索引内最新报告交易日/); assert.match(empty, /未知/);
    const missing = reportFixture('missing'); delete missing.trade_date;
    const invalid = renderPage({ ...baseState, indexItems: [missing, reportFixture('invalid', { trade_date: '2028-02-30' })] });
    assert.match(invalid, /索引内最新报告交易日/); assert.match(invalid, /未知/);
  }],
  ['page-filters-and-pagination-do-not-narrow-global-report-summary', () => {
    const indexItems = [
      reportFixture('A', { trade_date: '2028-02-07' }),
      reportFixture('B', { type: 'macro_report', trade_date: '2028-02-11' }),
      ...Array.from({ length: 14 }, (_, index) => reportFixture(`extra-${index}`, { trade_date: '2028-02-01' })),
    ];
    for (const search of ['?q=A', '?page=2', '?types=final_report']) {
      const html = renderPage({ ...baseState, indexItems }, search);
      assert.match(html, /索引内最新报告交易日/); assert.match(html, /2028-02-11/);
    }
  }],
  ['page-dates-error-does-not-hide-list-or-filters', () => {
    const html = renderPage({ ...baseState, datesError: error('dates') });
    assert.match(html, /class="v338-report-row"/); assert.match(html, /辅助数据日期暂不可用/); assert.match(html, /搜索报告/);
    assert.doesNotMatch(html, /报告索引加载失败/); assert.match(html, /筛选导航/);
  }],
  ['page-index-failure-does-not-promote-successful-module-date', () => {
    const html = renderPage({ ...baseState, indexItems: [], indexHasLoaded: false, indexReadAt: null, indexError: error('index'),
      dates: dates('2026-10-13').dates, datesHasLoaded: true, datesReadAt: '2030-01-01T00:00:00Z' });
    assert.match(html, /报告索引加载失败/); assert.match(html, /辅助数据日期读取完成/); assert.doesNotMatch(html, /2026-10-13/); assert.doesNotMatch(html, /class="v338-report-row"/);
  }],
  ['page-successful-empty-retains-scaffold-during-refresh', () => {
    const html = renderPage({ ...baseState, indexItems: [], indexLoading: true, datesLoading: true });
    assert.match(html, /暂无已登记报告/); assert.match(html, /筛选导航/); assert.match(html, /搜索报告/);
    assert.doesNotMatch(html, /aria-busy="true"/);
  }],
  ['page-refresh-error-retains-rows-and-labels-old-read-time', () => {
    const html = renderPage({ ...baseState, indexError: error('index') });
    assert.match(html, /class="v338-report-row"/); assert.match(html, /保留上次报告索引/); assert.match(html, /2030-01-01T01:00:00Z/);
    assert.match(html, /非研究数据时点/);
  }],
  ['page-stale-dates-are-labelled-as-auxiliary-request-state', () => {
    const html = renderPage({ ...baseState, dates: dates('2026-10-12').dates, datesHasLoaded: true,
      datesReadAt: '2030-01-01T00:00:00Z', datesError: error('dates') });
    assert.match(html, /上次辅助数据日期结果/); assert.doesNotMatch(html, /最新报告日期/); assert.match(html, /2030-01-01T00:00:00Z/);
  }],
  ['filter-controls-retained-during-background-read', () => {
    const html = renderPage({ ...baseState, indexLoading: true });
    assert.match(html, /筛选导航/); assert.match(html, /按报告类型筛选/);
    assert.match(html, /id="report-A"/);
  }],
  ['filter-controls-retained-after-refresh-error-even-with-empty-result', () => {
    const html = renderPage({ ...baseState, indexItems: [], indexError: error('index') });
    assert.match(html, /筛选导航/); assert.match(html, /按报告类型筛选/);
    assert.match(html, /报告索引刷新失败/);
  }],
  ['archive-search-and-all-editions-retain-distinct-same-day-ids', () => {
    const pair = ['first', 'final'].map((id, i) => reportFixture(id, {
      family: 'cme_options_research_markdown', type: 'options_report', title: '相同标题',
      bulletin_phase: i ? 'FINAL' : 'PRELIMINARY',
    }));
    const state = { ...baseState, indexItems: pair };
    const first = renderPage(state, '');
    assert.match(first, /id="report-final"/);
    assert.doesNotMatch(first, /id="report-first"/);
    const archive = renderPage(state, '?editions=all');
    assert.match(archive, /id="report-first"/);
    assert.match(archive, /id="report-final"/);
    assert.match(archive, /初版/); assert.match(archive, /终版/);
    for (const q of ['first', 'run-first', 'snapshot-first']) {
      const match = renderPage(state, '?q=' + q);
      assert.match(match, /id="report-first"/);
      assert.doesNotMatch(match, /id="report-final"/);
    }
  }],
  ['all-registered-families-have-real-archive-filter-options', () => {
    for (const type of ['gold_policy_daily', 'observation_report', 'observation_strategy_card', 'options_analysis', 'strategy_card', 'market_commentary']) {
      const html = renderPage({ ...baseState, indexItems: [reportFixture('archive', { type })] }, '?types=' + type);
      assert.ok(html.includes('value="' + type + '"'), type);
      assert.match(html, /id="report-archive"/);
    }
  }],
  ['event-candidates-retained-on-background-read-and-failure', () => {
    const Card = loader({ '@/adapters/eventFlow': {}, '@/adapters/eventFlowEvent': {}, '@/adapters/apiClient': {} })('@/pages/EventFlowDetailPage').EventRelatedReportsCard;
    for (const props of [{ isLoading: true, error: null }, { isLoading: false, error: error('index') }]) {
      const html = renderToStaticMarkup(React.createElement(Card, { reports: baseState.indexItems, indexHasLoaded: true,
        indexReadAt: baseState.indexReadAt, onOpen() {}, onRetry() {}, ...props }));
      assert.match(html, /同日候选 ·/); assert.match(html, /非研究数据时点/);
    }
  }],
  ['event-successful-empty-differs-from-initial-error', () => {
    const Card = loader({ '@/adapters/eventFlow': {}, '@/adapters/eventFlowEvent': {}, '@/adapters/apiClient': {} })('@/pages/EventFlowDetailPage').EventRelatedReportsCard;
    const html = renderToStaticMarkup(React.createElement(Card, { reports: [], indexHasLoaded: true, indexReadAt: baseState.indexReadAt,
      isLoading: false, error: error('index'), onOpen() {}, onRetry() {} }));
    assert.match(html, /暂无同日候选报告/); assert.match(html, /保留上次报告索引/);
  }],
);
const filter = process.argv.find(arg => arg.startsWith('--case='))?.slice(7);
let passed = 0, failed = 0;
for (const [name, test] of entries) {
  if (filter && name !== filter) continue;
  try { await test(); console.log(`${name}: PASS`); passed++; }
  catch (error) { console.error(`${name}: FAIL\n${error.stack}`); failed++; }
}
assert.ok(passed + failed > 0, 'No matching tests');
console.log(JSON.stringify({ passed, failed, realNetworkCalls: 0 }));
process.exitCode = failed ? 1 : 0;
