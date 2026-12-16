import type { WorkbenchEvidenceState } from '@/hooks/useWorkbenchEvidence';
import { AnalysisChartEmpty, AnalysisChartFrame } from '@/components/charts/AnalysisChart';
import { FAStatusPill } from '@/components/shared/FAStatusPill';
import { ResearchDetails } from '@/components/shared/ResearchDetails';
import { goldSourceLabel, researchDate, researchTime, researchQuality } from './goldPresentation';
import { readerValue } from '@/lib/readerLabels';

export function WorkbenchLiquidity({ source, refetch }: { source: WorkbenchEvidenceState['liquidity']; refetch: () => void }) {
  const data = source?.data;
  // Stable domain groups, each metric keeps its own unit. No liquidity netting.
  const groups = [ ['quantity', '数量'], ['funding', '融资'], ['credit', '信用'] ] as const;
  return <AnalysisChartFrame title="流动性与信用 · 分组观测" subtitle="数量、融资价格与信用分别阅读；不拼接为净流动性"
    status={<FAStatusPill tone="warn" dot={false}>{source?.isLoading ? '读取中' : source?.error ? '读取失败 · 原值待核验' : researchQuality(data?.status ?? 'unknown')}</FAStatusPill>}
    source="流动性与信用资料 · 各指标保留独立来源" observedAt={researchTime(data?.analysis_cutoff ?? data?.trade_date)} unit="各指标独立单位" comparisonWindow="已存日 / 周 / 月比较">
    {!data ? <AnalysisChartEmpty message={source?.isLoading ? '正在读取独立流动性结果。' : source?.error ? '流动性资料读取失败。' : '暂无已存流动性结果。'} onRetry={refetch} />
      : <div className="workbench-liquidity-groups">{groups.map(([key, label]) => {
        const group = data.groups[key];
        return <section key={key}><h3 className="fa-card-title">{label}</h3>
          {group?.metrics.length ? <dl>{group.metrics.map(metric => <div key={metric.symbol}><dt>{metric.label} <span className="fa-label">{metric.symbol}</span></dt><dd>
            <strong className="fa-num">{metric.value ?? '未提供'} {metric.unit || '单位未提供'}</strong><small>观测日 {metric.date == null ? '未提供' : researchDate(metric.date) ?? '日期待核验'} · 质量 {researchQuality(metric.quality.status)} · 状态 {researchQuality(metric.status)}</small>
            <small>来源 {metric.source_refs.length ? Array.from(new Set(metric.source_refs.map(ref => goldSourceLabel(typeof ref.source_id === 'string' ? ref.source_id : typeof ref.source === 'string' ? ref.source : null)))).join('；') : '来源待核'}</small>
            <small>日变化 {metric.daily_change ?? '未提供'} · 周变化 {metric.weekly_change ?? '未提供'} · 月变化 {metric.monthly_change ?? '未提供'} {metric.unit}</small>
            {metric.quality.reason ? <small>缺口：{readerValue(metric.quality.reason, '资料缺口待核验，请查看来源详情')}</small> : null}
            <ResearchDetails label={`${metric.label} 来源与比较锚点`}><p>前值日 {researchDate(metric.previous_date) ?? '未提供或待核验'}；周锚点 {researchDate(metric.weekly_anchor_date) ?? '未提供或待核验'}；月锚点 {researchDate(metric.monthly_anchor_date) ?? '未提供或待核验'}</p>
              <p>质量 {researchQuality(metric.quality.status)} · 状态 {researchQuality(metric.status)}{metric.quality.reason ? ` · 缺口：${readerValue(metric.quality.reason, '资料缺口待核验')}` : ''}</p></ResearchDetails>
          </dd></div>)}</dl> : <p className="fa-muted-text">未保存{label}指标及对应来源。</p>}
        </section>;
      })}</div>}
    <p className="fa-muted-text">这些读数还不能单独说明黄金方向。融资是否出事、成交是否变差，要分开看。</p>
  </AnalysisChartFrame>;
}
