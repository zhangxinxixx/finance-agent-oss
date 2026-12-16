import assert from 'node:assert/strict';
import { createHash, webcrypto } from 'node:crypto';
import { QueryClient } from '@tanstack/react-query';
import { loader, React, renderToStaticMarkup, cases } from './strategy-test-harness.mjs';
import { reportFixture, researchFixture, detailFixture, reportArtifact, weeklyRevisionFixture } from './report-qualification-fixtures.mjs';
const load = loader({'@/adapters/apiClient': {ApiError: class extends Error{}, fetchJson(){throw new Error('Network forbidden');}}});
const meta = load('@/components/reports/reportListMeta');
const adapter = load('@/adapters/reports');
const detailMeta = load('@/components/reports/reportDetailMeta');
const parts = item => ({ analysis: { key: 'analysis', label: '分析稿', available: true, format: 'markdown', content: reportArtifact(item).content } });
const view = item => adapter.normalizeReportDetail(detailFixture(item), parts(item));
const html = (component, props) => renderToStaticMarkup(React.createElement(load('react-router-dom').StaticRouter, {location:'/'}, React.createElement(component, props)));
const renderReportsCenter = items => html(load('@/features/reports/ReportsCenterView').ReportsCenterView, {
  allReports: items,
  filteredReports: items,
  pagedReports: items,
  latestTradeDate: items[0]?.trade_date ?? null,
  asset: 'XAUUSD',
  searchQuery: '',
  onSearchChange(){},
  filters: { reportTypes: [], asset: null, status: null, dataSource: null, dateRange: null },
  onFiltersChange(){},
  onResetFilters(){},
  activeReportTab: 'all',
  reportTabs: [{ value: 'all', label: '全部', count: items.length }],
  onReportTabChange(){},
  currentPage: 1,
  totalPages: 1,
  pageSize: 15,
  onPageChange(){},
  isRefreshing: false,
  onRefresh(){},
  onSelectReport(){},
});
const dailyReader = reportFixture('archived-market-analysis');
const archivedParts = parts(dailyReader);
const marketBody = '## 黄金盘面\n\n价格回到区间，关注下一根收盘。';
const auditSection = { section_id: 'research_quality', title: '研究生成与质量资格', body: '模型自动审阅：通过。' };
const originalBody = marketBody + '\n\n## ' + auditSection.title + '\n\n' + auditSection.body;
const readable = adapter.normalizeReportDetail({
  ...detailFixture(dailyReader), family: 'gold_macro_daily_markdown',
  structured_payload: { schema_version: 'gold_macro_daily_bundle.v1', sections: [auditSection] },
}, { ...archivedParts, analysis: { ...archivedParts.analysis, content: originalBody, format: 'markdown' } });
assert.equal(readable.tabs.analysis.content, marketBody);
assert.equal(readable.tabs.analysis.originalContent, originalBody);

await cases([
  ['rejected-draft-reader-keeps-the-generated-body-and-review-separate', async () => {
    const taskId = 'draft-task';
    const body = '## 短线分析\n\n本期原始观察。\n\n## 长线分析\n\n最后一段保留原文。\n';
    let response = { task_id: taskId, trade_date: '2026-11-28', as_of: '2026-11-28T08:55:29Z',
      model: 'test-model', body_markdown: body, review_status: 'needs_revision', publish_allowed: false,
      review_issues: ['区分名义利率和实际利率。'], method_markdown: '本次已归档的写作要求。' };
    const api = loader({ '@/adapters/apiClient': { fetchJson: async path => {
      assert.equal(path, '/api/gold/workspace/drafts/draft-task'); return response;
    } } })('@/adapters/goldWorkspace');
    const data = await api.fetchGoldMacroDailyDraft(taskId);
    assert.equal(data.body_markdown, body);
    let result = { data, isPending: false, isError: false };
    const page = loader({
      '@/adapters/apiClient': load('@/adapters/apiClient'),
      '@/adapters/goldWorkspace': api,
      'react-router-dom': { ...load('react-router-dom'), useParams: () => ({ taskId }) },
      '@tanstack/react-query': { useQuery: () => result, useQueryClient: () => ({}) },
    })('@/pages/GoldMacroDraftPage').default;
    const markup = html(page, {});
    for (const text of ['复核未通过', '短线分析', '最后一段保留原文。', '区分名义利率和实际利率。', '本次发送的日报提示词']) {
      assert.ok(markup.includes(text), text);
    }
    assert.doesNotMatch(markup, /精简摘要|阅读校订稿/);
    result = { ...result, isError: true, error: new Error('unavailable') };
    assert.doesNotMatch(html(page, {}), /最后一段保留原文/);
    response = { ...response, task_id: 'other-task' };
    await assert.rejects(api.fetchGoldMacroDailyDraft(taskId), /无法核对/);
  }],
  ['gold-macro-candidates-visible-without-merging-different-runs', () => {
    const model = load('@/components/reports/reportsPageModel');
    const items = ['morning', 'evening'].map(id => reportFixture(id, {
      type:'gold_macro_daily', family:'gold_macro_daily_markdown', trade_date:'2026-10-16',
      run_id:id, report_id:`gold_macro_daily:${id}`, publish_allowed:false,
      lifecycle_status:'needs_review', output_mode:'candidate', review_status:'pending',
      authority:'research_candidate',
      report_identity:{authority:'research_candidate',output_mode:'candidate',review_status:'pending',
        model_review_status:'pass',quality_eligible:true,publish_allowed:false,execution_ready:false},
    }));
    assert.equal(model.dedupeSupportedReports(items).length,2);
    const filters={reportTypes:['gold_macro_daily'],asset:'XAUUSD',status:null,dataSource:null,dateRange:null};
    assert.equal(model.filterReports(items,'黄金宏观日报',filters).length,2);
    for(const item of items) {
      assert.equal(meta.isSupportedReportType(item.type),true);
      assert.equal(meta.reportTypeLabel(item.type),'黄金宏观日报');
      assert.equal(meta.canOpenReport(item),true);
      assert.notEqual(meta.getReportListStatus(item).key,'published');
      assert.match(meta.getReportListStatus(item).description,/不可发布/);
      assert.doesNotMatch(meta.getReportListStatus(item).description,/冲突|未解释/);
      assert.match(detailMeta.getReportDetailStatus(view(item)).description,/不可发布/);
      assert.doesNotMatch(detailMeta.getReportDetailStatus(view(item)).description,/冲突|未解释/);
    }
  }],
  ['current-options-report-uses-verified-final-when-preliminary-was-edited-later', () => {
    const { dedupeSupportedReports } = load('@/components/reports/reportsPageModel');
    const shared = { type: 'options_report', family: 'cme_options_research_markdown',
      available: true, trade_date: '2026-12-09' };
    const final = reportFixture('final', { ...shared, bulletin_phase: 'FINAL', generated_at: '2026-12-10T17:00:00Z' });
    const first = reportFixture('first', { ...shared, bulletin_phase: 'PRELIMINARY', generated_at: '2026-12-10T18:00:00Z' });
    const selectedIds = items => Array.from(dedupeSupportedReports(items), item => item.report_id);
    assert.deepEqual(selectedIds([final, first]), ['final']);
    assert.deepEqual(selectedIds([first, final]), ['final']);
    assert.deepEqual(selectedIds([first]), ['first']);
    assert.deepEqual(selectedIds([first, { ...final, bulletin_phase: undefined }]), ['first']);
  }],
  ['original-readable-is-not-published', () => {
    const item = reportFixture();
    assert.equal(meta.canOpenReport(item), true);
    assert.equal(meta.getReportListStatus(item).key, 'unknown');
    assert.doesNotMatch(meta.getReportListStatus(item).label, /已发布|已批准/);
  }],
  ['permission-publication-validity-independent', () => {
    for (const publish_allowed of [undefined, null, true, false, 'true', 1]) {
      const item = reportFixture('permission', { publish_allowed });
      const state = meta.getReportListStatus(item);
      assert.notEqual(state.key, 'published');
      assert.equal(meta.canOpenReport(item), true);
      assert.match(state.description, publish_allowed === true ? /获准发布/ : publish_allowed === false ? /不可发布/ : /许可未知/);
      assert.equal(detailMeta.getReportDetailStatus(view(item)).description, state.description);
    }
    const item = reportFixture('accepted', { publish_allowed: true, publication_status: 'accepted', lifecycle_status: 'snapshot_bound' });
    assert.notEqual(meta.getReportListStatus(item).key, 'published');
    const positive = reportFixture('positive', { publish_allowed: true, lifecycle_status: 'published', review_status: 'approved' });
    positive.research_identity = researchFixture(positive);
    assert.equal(meta.getReportListStatus(positive).key, 'published');
    assert.match(meta.getReportListStatus(positive).description, /价位有效/);
    assert.equal(detailMeta.reportNeedsReadingWarning(view(positive)), false);
    const unknownValidity = { ...positive, research_identity: null };
    assert.match(meta.getReportListStatus(unknownValidity).description, /当前有效性未知/);
    assert.equal(detailMeta.reportNeedsReadingWarning(view(unknownValidity)), true);
    for (const overrides of [{data_status:'partial'}, {publication_status:'degraded'}, {review_status:'pending'}]) {
      const restricted = {...positive,...overrides};
      assert.equal(meta.getReportListStatus(restricted).referenceOnly,true);
      assert.equal(detailMeta.getReportDetailStatus(view(restricted)).referenceOnly,true);
      assert.match(meta.getReportListStatus(restricted).description,/已发布/);
    }
    assert.equal(meta.isObservationReport(reportFixture('unknown-readonly')),false);
    assert.equal(meta.isObservationReport(reportFixture('observed',{publication_status:'observe'})),true);
  }],
  ['observation-history-conflict-and-unknown-enums', () => {
    for (const type of ['observation_report','observation_strategy_card']) {
      const item = reportFixture(type, { type, family: type === 'observation_report' ? 'observation_report_markdown' : type, publish_allowed: false, output_mode: 'observe', authority: 'observation_only' });
      assert.equal(meta.getReportListStatus(item).key, 'review'); assert.equal(meta.canOpenReport(item), true);
      assert.equal(detailMeta.reportNeedsReadingWarning(view(item)), true);
      const rendered = html(load('@/components/reports/ReportDetailSections').ReportDetailHero, {data:view(item),metrics:[],onRefresh(){},tabs:[],activeTab:'analysis',onTabChange(){},summaryChips:[]});
      assert.match(rendered, /不可发布/);
      const unknownPermission = {...item,publish_allowed:null};
      const unknownHtml = renderReportsCenter([unknownPermission]);
      assert.match(unknownHtml,/许可待核验/); assert.doesNotMatch(unknownHtml,/不可发布/);
    }
    const history = reportFixture('history', { lifecycle_status: 'published', publish_allowed: false, authority: 'historical_only', output_mode: 'historical' });
    history.research_identity = researchFixture(history, 'historical');
    assert.equal(meta.getReportListStatus(history).key, 'archived'); assert.match(meta.getReportListStatus(history).label, /历史已发布/);
    assert.match(meta.getReportListStatus(history).description, /仅供历史参考/);
    const conflict = reportFixture('conflict', { publish_allowed: true, report_identity: { publish_allowed: false, authority: 'observation_only' } });
    assert.equal(meta.getReportListStatus(conflict).key, 'unknown'); assert.match(meta.getReportListStatus(conflict).description, /冲突/);
    const unknown = reportFixture('enum', { lifecycle_status: 'future_state', authority: 'future_authority' });
    assert.equal(meta.getReportListStatus(unknown).key, 'unknown');
  }],
  ['pending-observation-workflow-with-blocked-registry', () => {
    const identity = { authority: 'observation_only', output_mode: 'observe', review_status: 'blocked', publish_allowed: false };
    const item = reportFixture('observation', {
      type: 'observation_report', family: 'observation_report_markdown', authority: 'observation_only',
      output_mode: 'observe', publish_allowed: false, data_status: 'partial', lifecycle_status: 'needs_review',
      review_status: 'pending', report_identity: identity,
    });
    const detail = view(item);
    const state = detailMeta.getReportDetailStatus(detail);
    assert.equal(detail.meta.review_status, 'pending');
    assert.equal(state.key, 'review');
    assert.equal(state.referenceOnly, true);
    assert.equal(detailMeta.reportNeedsReadingWarning(detail), true);
    assert.match(state.description, /不可发布/);
    const hero = html(load('@/components/reports/ReportDetailSections').ReportDetailHero, {
      data: detail, metrics: [], onRefresh(){}, tabs: [], activeTab: 'analysis', onTabChange(){}, summaryChips: [],
    });
    assert.match(hero, /不可发布/);
    assert.doesNotMatch(hero, /资格冲突|获准发布/);
    for (const change of [{ review_status: 'approved' }, { publish_allowed: true }, { authority: 'research_candidate' }]) {
      assert.match(detailMeta.getReportDetailStatus(view({ ...item, ...change })).label, /资格冲突/);
    }
  }],
  ['same-projection-filters-cards-and-readonly-plan', () => {
    const fixtures = [reportFixture(),reportFixture('allowed',{publish_allowed:true}),reportFixture('denied',{publish_allowed:false})];
    const {filterReports} = load('@/components/reports/reportsPageModel');
    const filters = { reportTypes: [], asset: null, status: 'unknown', dataSource: null, dateRange: null };
    assert.equal(filterReports(fixtures,'',filters).length,2);
    assert.equal(filterReports(fixtures,'',{...filters,status:'published'}).length,0);
    for(const item of fixtures) {
      const state = meta.getReportListStatus(item), v=view(item);
      assert.equal(detailMeta.getReportDetailStatus(v).description,state.description);
      const centerHtml = renderReportsCenter([item]);
      assert.match(centerHtml,new RegExp(state.label));
      assert.doesNotMatch(centerHtml, new RegExp(state.description.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
      assert.equal(v.tabs.analysis.content,reportArtifact(item).content);
    }
    const shared = load('@/components/shared/ResearchTradePlanCard').ResearchTradePlanCard;
    const item = reportFixture('active-observation');
    assert.doesNotMatch(html(shared,{identity:researchFixture(item),referenceOnly:true}),/当前做单策略/);
    assert.match(html(shared,{identity:researchFixture(item)}),/当前做单策略/);
  }],
  ['identity-boundary-and-content-read', async () => {
    const item=reportFixture('requested',{publish_allowed:false});
    const requests=[];
    const isolated=loader({'@/adapters/apiClient':{ ApiError: class extends Error{}, fetchJson:async path=>{
      requests.push(path); return path.endsWith('/analysis') ? reportArtifact(item) : detailFixture(item);
    }}})('@/adapters/reports');
    const v=await isolated.fetchReportDetailView(item.report_id);
    assert.equal(v.meta.report_id,item.report_id); assert.equal(v.meta.publish_allowed,false); assert.equal(v.tabs.analysis.content,reportArtifact(item).content);
    assert.equal(requests.length,2);
    const wrong=loader({'@/adapters/apiClient':{ApiError:class extends Error{},fetchJson:async()=>detailFixture(reportFixture('wrong'))}})('@/adapters/reports');
    await assert.rejects(()=>wrong.fetchReportDetailView('requested'),/身份/);
    const mismatched=loader({'@/adapters/apiClient':{ApiError:class extends Error{},fetchJson:async path=>path.endsWith('/analysis')?reportArtifact(reportFixture('wrong')):detailFixture(item)}})('@/adapters/reports');
    const mismatchView=await mismatched.fetchReportDetailView(item.report_id);
    assert.equal(mismatchView.tabs.analysis,undefined); assert(mismatchView.warnings.length>0);
    const published=reportFixture('same',{publish_allowed:true,lifecycle_status:'published'});
    published.research_identity=researchFixture(published);
    assert.equal(detailMeta.reportSelectionDifference(published,view(published)),null);
    assert.match(detailMeta.reportSelectionDifference({...published,snapshot_id:'other'},view(published)),/身份|版本/);
    assert.equal(view(published).meta.asOf,published.research_identity.data_as_of);
  }],
  ['primary-before-evidence-and-only-verified-text-reused', async () => {
    const item = reportFixture('hash-bound'), detail = detailFixture(item);
    const body = { ...reportArtifact(item), artifact_id: detail.artifacts[0].artifact_id }, calls = [];
    const hash = text => createHash('sha256').update(text).digest('hex');
    detail.artifacts[0] = { ...detail.artifacts[0], report_id: item.report_id, sha256: hash(body.content) };
    detail.artifacts.push({ artifact_type: 'structured_json', artifact_id: 'evidence', report_id: item.report_id });
    let denied = false;
    class TransportError extends Error { constructor(status) { super(String(status)); this.status = status; } }
    const adapter = loader({ '@/adapters/apiClient': { ApiError: TransportError, async fetchJson(path) {
      const part = path.split('/').pop();
      calls.push(part);
      if (denied) throw new TransportError(404);
      if (part === 'analysis') return body;
      if (part === 'evidence') return { report_id: item.report_id, artifact_id: 'evidence', content: {} };
      return detail;
    } } }, { crypto: webcrypto, TextEncoder })('@/adapters/reports');
    const cache = new QueryClient();
    const options = { cache, onPrimaryRead(view) {
      assert.equal(view.tabs.analysis.content, body.content);
      assert.equal(view.tabs.evidence, undefined);
      assert.ok(!calls.includes('evidence'), 'reading starts before the evidence request');
    }};
    const read = (extra = {}) => adapter.fetchReportDetailView(item.report_id, undefined, { ...options, ...extra });
    for (const expected of [[item.report_id, 'analysis', 'evidence'], [item.report_id, 'evidence']]) {
      calls.length = 0; const view = await read();
      assert.ok(view.tabs.evidence); assert.deepEqual(calls, expected);
    }
    body.content = 'changed'; detail.artifacts[0].sha256 = hash(body.content);
    calls.length = 0; await read(); assert.deepEqual(calls, [item.report_id, 'analysis', 'evidence']);
    calls.length = 0; await read({ forceRead: true }); assert.ok(calls.includes('analysis'));
    detail.artifacts[0].sha256 = hash('CRLF or different bytes');
    for (let i = 0; i < 2; i++) {
      calls.length = 0; await read(); assert.ok(calls.includes('analysis'), 'a response without matching bytes is never cached');
    }
    denied = true; calls.length = 0;
    await assert.rejects(read(), cause => adapter.invalidatesReportDetail(cause));
    assert.deepEqual(calls, [item.report_id], 'cache cannot bypass fresh registration');
  }],
  ['index-permission-normalization-alias-and-refresh-projection', async () => {
    const items=[undefined,null,true,false,'true',1].map((publish_allowed,i)=>reportFixture(`index-${i}`,{publish_allowed}));
    const indexAdapter=loader({'@/adapters/apiClient':{ApiError:class extends Error{},fetchJson:async()=>({reports:items,asset:'XAUUSD'})}})('@/adapters/reports');
    const index=await indexAdapter.fetchReportsIndex();
    assert.deepEqual(Array.from(index.reports,item=>item.publish_allowed),[null,null,true,false,null,null]);
    const item=reportFixture('canonical',{publish_allowed:true,lifecycle_status:'published'});
    item.research_identity=researchFixture(item);
    const aliasAdapter=loader({'@/adapters/apiClient':{ApiError:class extends Error{},fetchJson:async path=>path.endsWith('/analysis')?reportArtifact(item):detailFixture(item)}})('@/adapters/reports');
    assert.equal((await aliasAdapter.fetchReportDetailView(item.run_id)).report_id,item.report_id);
    const rendered=html(load('@/components/reports/ReportDetailSections').ReportDetailHero,{data:view(item),metrics:[],onRefresh(){},tabs:[],activeTab:'analysis',onTabChange(){},summaryChips:[],qualificationPending:true});
    assert.match(rendered,/资格待重新核验/);assert.doesNotMatch(rendered,/获准发布|已发布/);
  }],
  ['weekly-detail-reads-existing-structured-qualification', () => {
    for (const publicationStatus of ['observe', 'accepted']) {
      const {item, detail} = weeklyRevisionFixture(publicationStatus);
      assert.equal(Object.hasOwn(detail, 'publish_allowed'), false);
      assert.equal(Object.hasOwn(detail, 'publication_status'), false);
      const v = adapter.normalizeReportDetail(detail, parts(item));
      assert.equal(v.meta.publish_allowed, item.publish_allowed);
      assert.equal(v.meta.publication_status, item.publication_status);
      const state = detailMeta.getReportDetailStatus(v);
      assert.match(state.description, item.publish_allowed ? /获准发布/ : /不可发布/);
      assert.doesNotMatch(state.description, /许可未知|已发布/);
      assert.equal(state.key, meta.getReportListStatus(item).key);
      assert.equal(v.tabs.analysis.content, reportArtifact(item).content);
      assert.match(html(load('@/components/reports/ReportDetailSections').ReportDetailHero,
        {data:v,metrics:[],onRefresh(){},tabs:[],activeTab:'analysis',onTabChange(){},summaryChips:[]}),
        item.publish_allowed ? /获准发布/ : /不可发布/);
      for (const structured_payload of [null, {}, {publish_allowed:'false', publication_status:1}]) {
        const missing = adapter.normalizeReportDetail({...detail, structured_payload}, parts(item));
        assert.equal(missing.meta.publish_allowed, null);
        assert.match(detailMeta.getReportDetailStatus(missing).description, /许可未知/);
      }
      for (const overrides of [{publish_allowed:!item.publish_allowed}, {publication_status:'different_status'}]) {
        const conflict = adapter.normalizeReportDetail({...detail,...overrides}, parts(item));
        assert.equal(detailMeta.getReportDetailStatus(conflict).key, 'unknown');
        assert.match(detailMeta.getReportDetailStatus(conflict).description, /冲突/);
      }
    }
    const unrelated = reportFixture('non-weekly');
    const v = adapter.normalizeReportDetail({...detailFixture(unrelated),structured_payload:{publish_allowed:true,publication_status:'accepted'}},parts(unrelated));
    assert.equal(v.meta.publish_allowed,null);
    assert.match(detailMeta.getReportDetailStatus(v).description,/许可未知/);
  }],
]);
