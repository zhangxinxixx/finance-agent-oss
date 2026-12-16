import { useState, type ReactNode } from 'react';
import type { BriefPriceMap, GoldWorkspace } from '@/types/gold-workspace';
import { HomePriceMap } from '@/components/home-workbench/HomeDailyBrief';
import { ResearchPageTabs } from '@/components/shared/ResearchPageTabs';
import type { WorkbenchEvidenceState } from '@/hooks/useWorkbenchEvidence';
import { Link } from 'react-router-dom';
import { GoldImpactBadge } from '@/components/shared/GoldImpactBadge';
import { HomeRates, HomePolicy, HomeLiquidity, HomeFlows, HomeOptions, HomeEvents } from '@/components/home-workbench/HomeEvidenceCharts';

const EMPTY_SOURCE = { data: null, isLoading: false, error: null };
const EMPTY_EVIDENCE: WorkbenchEvidenceState = {
  loading: false, fetchedAt: null, history: EMPTY_SOURCE,
  fedwatch: { ...EMPTY_SOURCE, history: EMPTY_SOURCE }, cme: EMPTY_SOURCE,
  calendar: EMPTY_SOURCE, refetch: () => undefined,
};
const TOPICS = [
  { key: 'rates-dollar', tab: '利率', label: '美债收益率曲线', href: '/rates-dollar' },
  { key: 'policy-inflation', tab: '政策', label: '市场政策预期', href: '/rates-dollar?section=policy' },
  { key: 'liquidity', tab: '流动性', label: '美元融资与信用', href: '/rates-dollar?section=liquidity' },
  { key: 'flows', tab: '资金', label: '黄金资金与需求', href: '/market-monitor#market-pricing-chain' },
  { key: 'cme', tab: '期权', label: '期货期权结构', href: '/cme-options' },
  { key: 'events', tab: '事件', label: '接下来要验证的事件', href: '/event-flow' },
] as const;

const TOPIC_FACTOR_KEYS: Record<string, readonly string[]> = {
  'rates-dollar': ['US02Y', 'US10Y', 'US30Y', 'DXY', 'REAL10Y', 'REAL_10Y', 'T10YIE'],
  'policy-inflation': ['FEDFUNDS', 'CPI_YOY', 'CORE_PCE_YOY', 'NFP'],
  liquidity: ['SOFR', 'EFFR', 'RESERVES', 'TGA', 'ON_RRP_USAGE', 'HY_OAS', 'IG_OAS'],
  flows: ['GLD_HOLDINGS', 'ETF_GOLD_HOLDINGS', 'IAU_HOLDINGS', 'CENTRAL_BANK_GOLD', 'ASIA_GOLD_PREMIUM'],
  cme: ['CME_OI', 'GC_OPTIONS'],
  events: [],
};

function topicImpactBadge(key: string, data: GoldWorkspace | null, reviewOnly: boolean, ready: boolean) {
  if (reviewOnly) return { label: '历史参考', tone: 'dim' as const };
  const keys = TOPIC_FACTOR_KEYS[key] ?? [];
  const impacts = new Set(
    (data?.factors ?? [])
      .filter(f => keys.includes(f.key) && f.status !== 'unavailable')
      .map(f => f.impact)
      .filter(impact => impact && impact !== 'unconfirmed'),
  );
  if (impacts.has('mixed') || (impacts.has('supportive') && impacts.has('pressure'))) {
    return { label: '分歧', tone: 'warn' as const };
  }
  if (impacts.has('supportive')) return { label: '利多', tone: 'up' as const };
  if (impacts.has('pressure')) return { label: '利空', tone: 'down' as const };
  return { label: ready ? '未定' : '待观测', tone: 'dim' as const };
}

export function WorkbenchTopicGrid({ data, reviewOnly, evidence = EMPTY_EVIDENCE, workspaceLoading = false, workspaceError = null, priceMap, ticker }: {
  data: GoldWorkspace | null; reviewOnly: boolean; evidence?: WorkbenchEvidenceState;
  workspaceLoading?: boolean; workspaceError?: Error | null; priceMap?: BriefPriceMap | null; ticker?: ReactNode;
}) {
  const [choice, setChoice] = useState<string | null>(null);
  const tabs: Array<{ key: string; label: string }> = TOPICS.map(topic => ({ key: topic.key, label: topic.tab }));
  if (ticker) tabs.push({ key: 'quotes', label: '行情' });
  if (priceMap) tabs.unshift({ key: 'levels', label: '价位' });
  const active = tabs.find(item => item.key === choice)?.key ?? tabs[0].key;
  const topic = TOPICS.find(item => item.key === active);
  const common = { workspace: data, retry: evidence.refetch, loading: workspaceLoading, error: workspaceError };
  const charts = {
    'rates-dollar': <HomeRates {...common} source={evidence.history} />,
    'policy-inflation': <HomePolicy source={evidence.fedwatch} retry={evidence.refetch} />,
    liquidity: <HomeLiquidity source={evidence.liquidity} workspace={data} retry={evidence.refetch} />,
    flows: <HomeFlows {...common} history={evidence.history} />,
    cme: <HomeOptions source={evidence.cme} retry={evidence.refetch} />,
    events: <HomeEvents workspace={data} source={evidence.calendar} retry={evidence.refetch} />,
  };
  return <section className="workbench-topics home-visual" id="gold-topics" aria-label="市场图表">
    <ResearchPageTabs items={tabs} value={active} onChange={setChoice} label="选择市场图表" />
    <div className="home-visual-pane" data-topic={active}>
      <header className="home-visual-heading"><h2>{topic?.label ?? (active === 'quotes' ? '行情快照' : '黄金关键价位')}</h2>
        {topic ? <Link to={topic.href}>查看详情</Link> : null}</header>
      {topic ? <><div className="home-evidence-body">{charts[topic.key]}</div>
        <p className="home-visual-impact">对黄金的影响 <GoldImpactBadge presentation={topicImpactBadge(topic.key, data, reviewOnly, Boolean(data))} /></p></>
        : active === 'quotes' ? ticker : priceMap ? <HomePriceMap map={priceMap} /> : null}
    </div>
  </section>;
}
