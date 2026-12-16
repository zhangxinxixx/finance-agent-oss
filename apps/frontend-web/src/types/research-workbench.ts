import type { ResearchIdentity } from './research-identity';
import type { NormalizedResearchEvidence, ImpactLabel } from './research-evidence';

export const FACTOR_REGISTRY = [
  ['real', '10Y 实际利率', 'rates'], ['usd', '美元同窗响应', 'rates'],
  ['curve', '短长期收益率与利差', 'rates'], ['compensation', '市场通胀补偿', 'rates'],
  ['broad-dollar', '广义美元背景', 'rates'], ['fiscal-term', '财政供给与期限溢价', 'rates'],
  ['cpi', 'CPI 公布预期差', 'macro'], ['inflation-trend', '统计通胀趋势与动量', 'macro'],
  ['pce', '核心 PCE 下一发布', 'macro'], ['growth', '增长就业及修订', 'macro'],
  ['policy', '政策三态定价', 'macro'], ['oil', '能源传导', 'macro'],
  ['credit', '高收益信用利差', 'liquidity'], ['funding-price', '隔夜融资价格', 'liquidity'],
  ['funding-quantity', '准备金与资金数量', 'liquidity'], ['execution-liquidity', '成交流动性与成本', 'liquidity'],
  ['gld', 'GLD 黄金持仓', 'funds'], ['central-bank', '央行购金', 'funds'], ['premium', '亚洲实物溢价', 'funds'],
  ['cme', 'CME 库存集中', 'structure'], ['cftc', 'CFTC 管理基金净仓', 'structure'],
  ['ratio', '金银比', 'structure'], ['price-response', '同窗价格与结构验证', 'price'],
] as const;
export type FactorId = typeof FACTOR_REGISTRY[number][0];
export type FactorGroup = typeof FACTOR_REGISTRY[number][2];
export type WorkbenchSelection = { mode: 'observation' | 'frozen_research'; snapshotId?: string | null; runId?: string | null; researchVersion?: string | null; resultId?: string | null; viewId?: string | null; resultHash?: string | null };
export interface WorkbenchView {
  view_id: string; label: string; horizon_key: string | null; horizon_label: string | null;
  scenario_key: string | null; scenario_label: string | null;
}
export interface WorkbenchDelivery {
  result_id: string; content_hash: string; default_view_id: string; selected_view_id: string; views: WorkbenchView[];
  fulltext: { available: boolean; content_hash: string | null; title: string | null };
}
export interface WorkbenchVersion {
  result_id: string; snapshot_id: string; run_id: string; content_hash: string;
  trade_date: string | null; as_of: string | null; produced_at: string; label: string;
  default_view_id: string; views: WorkbenchView[]; fulltext_available: boolean;
}
export interface WorkbenchVersions {
  schema_version: 'research_workbench_versions.v1'; status: 'available' | 'partial' | 'unavailable';
  generated_at: string | null; items: WorkbenchVersion[]; reason_codes: string[]; execution_allowed: false;
}
export interface WorkbenchFulltextSelection {
  resultId: string; viewId: string; snapshotId: string; runId: string;
  resultContentHash: string; fulltextContentHash: string;
}
export interface WorkbenchFulltext {
  schema_version: 'research_workbench_fulltext.v1'; status: 'available' | 'unavailable';
  identity: { result_id: string; view_id: string; snapshot_id: string; run_id: string; content_hash: string };
  title: string | null; markdown: string | null; content_hash: string | null; execution_allowed: false;
}
export interface WorkbenchFact {
  kind?: 'observation' | 'input_reference';
  key: string; label: string; value: number | string | null; unit: string | null;
  observed_date: string | null; observed_at: string | null; source_id: string | null;
  source_version: string | null; quality_status: string; missing_reason: string | null;
  source_path?: string | null; source_payload_hash?: string | null; reported_record?: Record<string, unknown> | null;
}

export interface LegacyResearchSource {
  kind: 'legacy_snapshot_agent'; snapshot_payload_hash: string;
  agents: Array<{ id: string; agent_name: string; module: string; version: string; payload_hash: string }>;
  report_id: string | null; snapshot_status: string; output_mode: 'candidate'; publish_allowed: false;
  narrative: null | { title: string; markdown: string; content_hash: string; source_agent_id: string; source_payload_hash: string };
  unmapped_passport: Array<Record<string, unknown>>; reason_codes: string[];
}
export interface WorkbenchFactor {
  conclusion_id?: string | null;
  id: FactorId; label: string; group: FactorGroup; status: 'available' | 'partial' | 'unknown';
  facts: WorkbenchFact[]; impact_label: ImpactLabel; impact_horizon: string | null;
  mechanism: string | null; price_response: string | null; counterevidence: string[];
  next_verification: string | null; consumption_status: 'proven' | 'mirror' | 'unknown';
}
export interface WorkbenchSummary {
  title: string | null; mechanism: string | null; change: string | null;
  counterevidence: string | null; gap: string | null; next_verification: string | null;
}
export interface WorkbenchFocusSummary {
  id: string; label: string; factor_id: FactorId; identity: string | null;
  fact_summary: string | null; window: string | null; mechanism: string | null;
  price_response: string | null; next_verification: string | null;
}
export interface WorkbenchCompetingExplanation {
  label: string | null; evidence: string | null; counterevidence: string | null;
  next_verification: string | null; status: string | null;
}
export interface ResearchWorkbench {
  schema_version: 'research_workbench.v1'; mode: WorkbenchSelection['mode'];
  status: 'available' | 'partial' | 'unavailable' | 'mismatched'; generated_at: string | null;
  identity: null | { snapshot_id: string; run_id: string | null; content_hash: string | null; as_of: string | null; research_identity: ResearchIdentity | null; result_id?: string | null; view_id?: string | null };
  delivery?: WorkbenchDelivery | null;
  legacy_source?: LegacyResearchSource | null;
  factors: WorkbenchFactor[]; focus_factor_ids: FactorId[];
  sections: { summary?: WorkbenchSummary | null; focus_summaries?: WorkbenchFocusSummary[]; competing_explanations?: WorkbenchCompetingExplanation[];
    causal_chain: unknown[]; cross_asset_response: unknown; daily_comparison: unknown; counterevidence: string[]; reassessment_paths: unknown[] };
  evidence_projection: NormalizedResearchEvidence | null; reason_codes: string[]; execution_allowed: false;
}
