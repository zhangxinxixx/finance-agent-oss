import type { ResearchIdentity } from "@/types/research-identity";
import type { ResearchTradePlan } from "@/types/research-trade-plan";
import type { ArtifactRef } from "@/types/artifact";
import type { DataStatus, ReportFormat, ReportMeta, SourceRef } from "@/types/common";

import type { GoldMacroOverview } from "@/types/gold-mainlines";
import type { ResultIdentity } from "@/types/result-identity";
import type { RunQualification } from "@/types/run-qualification";

export type ReportType = "final_report" | "strategy_card" | "options_report" | "macro_report" | "observation_report" | "observation_strategy_card" | string;
export type ReportFamily = "cme_options_visual" | "final_report_markdown" | "options_report_markdown" | "jin10_daily_visual" | "jin10_weekly_visual" | "observation_report_markdown" | "observation_strategy_card";

export interface ReportIndexItem {
  type: ReportType;
  trade_date: string;
  run_id: string | null;
  snapshot_id?: string | null;
  generated_at?: string | null;
  analysis_cutoff?: string | null;
  report_id?: string | null;
  family?: string | null;
  title?: string | null;
  source_title?: string | null;
  bulletin_phase?: "FINAL" | "PRELIMINARY";
  format: string;
  available: boolean;
  status?: string | null;
  data_status?: string | null;
  lifecycle_status?: string | null;
  review_status?: string | null;
  output_mode?: string | null;
  publish_allowed?: boolean | null;
  authority?: string | null;
  publication_status?: string | null;
  /** Detail projection can flag conflicting source values without resolving them. */
  qualification_conflict?: boolean;
  report_identity?: ReportIdentityView | null;
  research_identity?: ResearchIdentity | null;
}

export interface ReportsIndexQueryParams {
  asset?: string;
  reportType?: string;
  tradeDate?: string;
  dateFrom?: string;
  dateTo?: string;
  status?: string;
  q?: string;
  todayOnly?: boolean;
  page?: number;
  limit?: number;
  registeredOnly?: boolean;
}

export interface ReportsIndexResponse {
  asset: string;
  reports: ReportIndexItem[];
  total?: number;
  page?: number | null;
  limit?: number | null;
  today_only?: boolean;
}

export interface ReportDateItem {
  trade_date: string;
  modules: string[];
  latest_run_id: string | null;
  has_final_report: boolean;
  has_strategy_card: boolean;
}

export interface ReportsDatesResponse {
  asset: string;
  dates: ReportDateItem[];
  total_dates: number;
}

export interface FinalReportResponse {
  asset: string;
  trade_date: string;
  run_id: string;
  content: string;
  format?: string;
}

export interface VisualReportResponse {
  article_id?: string;
  asset?: string;
  trade_date: string;
  run_id: string;
  title?: string;
  content: string;
  format: string;
  path?: string;
  source_url?: string;
}

export interface ReportSelection {
  type?: ReportType;
  family?: ReportFamily;
  date?: string | null;
  run_id?: string | null;
}

export interface FinalReportView extends FinalReportResponse {
  report_type: ReportType;
  source_endpoint: string;
  content_length: number;
  warning_count: number;
}

export interface VisualReportView extends VisualReportResponse {
  report_family: ReportFamily;
  source_endpoint: string;
}

export type Jin10Subview = "agent_analysis" | "daily_visual" | "raw_article";

export interface Jin10ArtifactView {
  kind: "markdown" | "html";
  available: boolean;
  content?: string;
  path?: string;
  asset_base_url?: string;
}

export interface Jin10QualityAuditReason {
  code: string;
  message?: string;
}

export interface Jin10QualityAudit {
  status: "accepted" | "needs_review" | "rejected" | string;
  checked_at?: string | null;
  reasons: Jin10QualityAuditReason[];
  reason_codes: string[];
}

export interface Jin10ReportBundleResponse {
  asset: string;
  trade_date: string;
  run_id: string;
  article_id?: string;
  title?: string;
  source_url?: string;
  generated_at?: string | null;
  default_view: Jin10Subview;
  views: Record<Jin10Subview, Jin10ArtifactView>;
  quality_audit?: Jin10QualityAudit | null;
}

export interface Jin10ReportBundleView extends Jin10ReportBundleResponse {
  report_family: "jin10_daily_visual";
  source_endpoint: string;
}

/** Jin10 周报 API 返回结构 (/api/jin10/weekly-report/*) */
export interface Jin10WeeklyReportResponse {
  article_id: string;
  date: string;
  title: string;
  report_type: string;
  category: string;
  source_url: string;
  image_count?: number;
  asset_base_url?: string;
  content: string;
  format: string;
}

export interface Jin10WeeklyReportView extends Jin10WeeklyReportResponse {
  report_family: "jin10_weekly_visual";
  source_endpoint: string;
}

export interface ReportWarningItem {
  code: string;
  message: string;
  severity?: string;
  field?: string | null;
  hint?: string | null;
}

export interface BackendSourceRef {
  source_id: string;
  source_name: string;
  source_type: string;
  symbol?: string | null;
  observation_date?: string | null;
  retrieved_at?: string | null;
  data_date?: string | null;
  endpoint?: string | null;
  captured_at?: string | null;
  file_path?: string | null;
  sha256?: string | null;
  url?: string | null;
  status?: string | null;
}

export interface BackendArtifactRef {
  artifact_id: string;
  artifact_type: string;
  file_path: string;
  version?: string | null;
  generated_at?: string | null;
  sha256?: string | null;
}

export interface ReportArtifactResponse extends BackendArtifactRef {
  label?: string | null;
  content_type?: string | null;
  report_id?: string | null;
  is_primary?: boolean;
}

export type ReportMacroSummary = Pick<GoldMacroOverview, "as_of" | "dominant_mainline" | "net_bias" | "risk_score" | "one_line_conclusion"> & {
  theme_rankings: Pick<GoldMacroOverview["theme_rankings"][number], "rank" | "mainline_id" | "mainline" | "label" | "direction" | "score">[];
  verification_matrix: Pick<GoldMacroOverview["verification_matrix"][number], "status">[];
};

export interface ReportDetailResponse {
  superseded_by_report_id?: string | null;
  reader_brief?: string | null;
  reader_markdown?: string | null;
  run_id?: string | null;
  snapshot_id?: string | null;
  data_status: string;
  source_refs: BackendSourceRef[];
  artifact_refs: BackendArtifactRef[];
  warnings: ReportWarningItem[];
  report_id: string;
  family: string;
  title: string;
  asset?: string | null;
  trade_date?: string | null;
  lifecycle_status: string;
  review_status?: string;
  publish_allowed?: boolean | null;
  qualification?: RunQualification | null;
  authority?: string | null;
  output_mode?: string | null;
  publication_status?: string | null;
  generated_at?: string | null;
  llm_audits?: ReportLLMAuditSummary[];
  artifacts: ReportArtifactResponse[];
  input_snapshot_ids: string[];
  review_items: Array<Record<string, unknown>>;
  structured_payload?: Record<string, unknown> | null;
  report_identity?: ReportIdentityView | null;
  /** Formal Gold result identity; observation report identity remains separate. */
  research_identity?: ResearchIdentity | null;
  current_context?: { gold_macro_overview?: ReportMacroSummary | null; market_odds?: Record<string, unknown> | null; context_as_of?: string | null; relationship: "current_context_only" } | null;
  result_identity?: ResultIdentity | null;
  gold_macro_overview?: GoldMacroOverview | null;
  market_odds_evidence?: MarketOddsEvidenceViewModel | null;
}

export interface ReportLLMAuditSummary {
  audit_id: string;
  call_id: string;
  status: string;
  caller: string;
  provider_resolved?: string | null;
  model_resolved?: string | null;
  reasoning_effort_resolved?: string | null;
  prompt_message_count: number;
  prompt_char_count: number;
  response_char_count: number;
  run_id?: string | null;
  report_id?: string | null;
  created_at?: string | null;
}

export interface MarketOddsTraditionalReference {
  key: string;
  label: string;
  asset: string;
  value?: number | string | null;
  unit?: string;
  change_text?: string | null;
  observed_at?: string | null;
  source: string;
  status: "available" | "stale" | "unavailable";
  note?: string | null;
}

export interface MarketOddsDomainCardMover {
  item_id: string;
  outcome_label: string;
  asset: string;
  probability: number;
  probability_raw: string;
  change_24h?: number | null;
  change_1w?: number | null;
  horizon_end?: string | null;
  liquidity_usd?: number | null;
  volume_24h_usd?: number | null;
  event_url?: string | null;
}

export interface MarketOddsDomainCard {
  group_key: string;
  title: string;
  item_count: number;
  accepted_count: number;
  lead_signal: string;
  top_movers: MarketOddsDomainCardMover[];
  traditional_market_reference: string;
  gold_transmission: string;
  watch_conditions: string[];
}

export interface MarketOddsEvidenceItemView {
  item_id: string;
  panel_id: string;
  group_key?: string | null;
  event_title?: string | null;
  event_slug?: string | null;
  event_url?: string | null;
  asset: string;
  event_type?: string | null;
  target_value?: number | string | null;
  target_unit?: string | null;
  outcome_label: string;
  raw_outcome_label?: string | null;
  predicate: string;
  probability: number;
  probability_raw: string;
  probability_semantics: string;
  change_24h?: number | null;
  change_1w?: number | null;
  best_bid?: number | null;
  best_ask?: number | null;
  spread_pp?: number | null;
  volume_24h_usd?: number | null;
  liquidity_usd?: number | null;
  contract_id?: string | null;
  mutually_exclusive?: boolean | null;
  settlement_rule_excerpt?: string | null;
  settlement_rule_hash?: string | null;
  quote_origin?: string | null;
  horizon_end: string;
  extraction_status: string;
  extraction_confidence?: number | null;
  validation_flags?: string[];
  anchor_kind?: "figure" | "json" | "legacy" | null;
  anchor_status?: "anchored" | "unproven" | "legacy_unverified" | null;
  source_sha256?: string | null;
  source_locator?: string | null;
  source_path?: string | null;
  source_url?: string | null;
  page_no?: number | null;
  figure_id?: string | null;
  bbox?: number[] | null;
  ocr_text: string;
  observed_at?: string | null;
  freshness_status?: string | null;
  analysis_eligible?: boolean;
  analysis_block_reasons?: string[];
  horizon_start?: string;
  image_url?: string | null;
  image_kind?: "figure_crop" | "original_page" | null;
  image_available?: boolean | null;
  image_unavailable_reason?: string | null;
  source_refs: Array<Record<string, unknown>>;
  evidence_refs: Array<Record<string, unknown>>;
}

export interface MarketOddsQualitySummary {
  total_items?: number;
  accepted_items?: number;
  needs_review_items?: number;
  rejected_items?: number;
  analysis_eligible_items?: number;
  freshness_counts?: Record<string, number>;
  image_available_count?: number;
  evaluated_at?: string | null;
}

export interface MarketOddsSnapshotSummary {
  trade_date: string;
  article_id: string;
  report_id: string;
  as_of: string;
  source_kind?: string | null;
  headline?: string | null;
  source_verification_status: string;
  extraction_status: string;
  panel_count: number;
  item_count: number;
  accepted_item_count: number;
  needs_review_item_count: number;
  assets: string[];
  has_gold_silver: boolean;
  image_available_count: number;
}

export interface MarketOddsHistoryResponse {
  items: MarketOddsSnapshotSummary[];
  count: number;
}

export interface MarketOddsEvidenceViewModel {
  article_id?: string | null;
  report_id?: string | null;
  trade_date?: string | null;
  as_of: string;
  source_kind?: string | null;
  platform_id?: string | null;
  source_role: "supplemental_source";
  source_verification_status: string;
  extraction_status: string;
  panel_count: number;
  headline?: string | null;
  overview?: string | null;
  groups: Array<{ group_key: string; label: string; items: MarketOddsEvidenceItemView[] }>;
  domain_cards?: MarketOddsDomainCard[];
  traditional_references?: MarketOddsTraditionalReference[];
  interpretation: Record<string, unknown>;
  analysis_context?: {
    source: "accepted_agent_analysis" | "deterministic_fallback";
    quality_status: "accepted" | "unavailable";
    structure_summary: string;
    gold_implication: string;
    confirmation_variables: string[];
  };
  internal_comparisons: Array<{
    comparison_status: "supports" | "conflicts";
    reason_codes: string[];
    external_probability: number;
    internal_probability: number;
    probability_gap: number;
    observation_gap_hours?: number;
    aggregation_allowed: false;
    external_item_id?: string | null;
    internal_event_id?: string | null;
  }>;
  evidence_items: MarketOddsEvidenceItemView[];
  quality_summary?: MarketOddsQualitySummary;
  latest_attempt?: Record<string, unknown> | null;
  parser_version: string;
  feature_schema_version: string;
}

export interface ReportGenerationTrace {
  llm?: {
    provider?: string | null;
    model?: string | null;
    generated_at?: string | null;
    token_usage?: Record<string, unknown> | null;
    source?: string | null;
  } | null;
  vlm?: {
    provider?: string | null;
    model?: string | null;
    content_stage?: string | null;
    chart_render_mode?: string | null;
    status?: string | null;
    vision_layout_status?: string | null;
    reason?: string | null;
  } | null;
  quality_audit?: {
    status?: string | null;
    checked_at?: string | null;
    reason_count?: number | null;
    semantic_review_status?: string | null;
    chart_text_issue_count?: number | null;
    chart_text_issues?: Array<{
      figure_id?: string | null;
      image_path?: string | null;
      title?: string | null;
      text_len?: number | null;
      sample?: string | null;
    }>;
  } | null;
  asset_audit?: {
    status?: string | null;
    markdown_image_refs?: number | null;
    markdown_image_ref_occurrences?: number | null;
    raw_chart_count?: number | null;
    chart_image_refs?: number | null;
    figure_files?: number | null;
    parser_figures_total?: number | null;
    missing_refs?: string[];
    extra_files?: string[];
    count_issues?: Array<Record<string, unknown>>;
  } | null;
  source_counts?: {
    source_refs?: number | null;
    charts?: number | null;
    original_images?: number | null;
    artifacts?: number | null;
  } | null;
  strategy_handoff?: {
    scenario_paths?: Array<{ title?: string | null; summary?: string | null; invalid?: string | null }>;
    trading_implications?: Array<{ title?: string | null; summary?: string | null; invalid?: string | null }>;
    source_artifact_refs?: string[];
  } | null;
}

export interface ReportArtifactPayloadResponse {
  report_id: string;
  artifact_id: string;
  artifact_type: string;
  content_type?: string | null;
  path?: string | null;
  asset_base_url?: string | null;
  content: unknown;
}

export type ReportArtifactTabKey = "analysis" | "source" | "visual" | "evidence";

export interface ReportArtifactContentView {
  key: ReportArtifactTabKey;
  label: string;
  available: boolean;
  artifact_type?: string | null;
  content_type?: string | null;
  format: ReportFormat;
  content: string;
  originalContent?: string;
  path?: string | null;
  asset_base_url?: string | null;
  source_endpoint: string;
}

export interface ReportDetailMeta extends ReportMeta {
  superseded_by_report_id?: string;
  report_id: string;
  family: string;
  title: string;
  lifecycle_status: string;
  review_status?: string;
  input_snapshot_ids: string[];
  warning_count: number;
  artifact_count: number;
  report_identity?: ReportIdentityView | null;
  publish_allowed?: boolean | null;
  authority?: string | null;
  output_mode?: string | null;
  publication_status?: string | null;
  qualification?: RunQualification | null;
  /** Conflicting explicit values in the detail read model; presentation only. */
  qualification_conflict?: boolean;
}

export interface ReportIdentityView {
  analysis_cutoff?: string | null;
  report_type?: string | null;
  family?: string | null;
  output_mode?: string | null;
  publish_allowed?: boolean | null;
  review_status?: string | null;
  authority?: string | null;
  publication_status?: string | null;
}

/** A registered citation, not an independent publisher or a live source status. */
export interface ReportSourceRef extends SourceRef {
  source_id?: string | null;
  symbol?: string | null;
  observation_date?: string | null;
  retrieved_at?: string | null;
  recorded_status?: string | null;
}

export interface ReportDetailView {
  original_url?: string | null;
  reader_brief?: string | null;
  final_trade_plan?: ResearchTradePlan | null;
  report_id: string;
  meta: ReportDetailMeta;
  data_status: DataStatus;
  source_refs: ReportSourceRef[];
  artifact_refs: ArtifactRef[];
  warnings: ReportWarningItem[];
  /** Registered JSON attachments. Never count them as read until the user opens them. */
  deferred_evidence_ids?: string[];
  tabs: Partial<Record<ReportArtifactTabKey, ReportArtifactContentView>>;
  available_tabs: ReportArtifactTabKey[];
  structured_payload?: Record<string, unknown> | null;
  research_identity?: ResearchIdentity | null;
  current_context?: ReportDetailResponse["current_context"];
  result_identity: ResultIdentity | null;
  generation_trace?: ReportGenerationTrace | null;
  gold_macro_overview?: GoldMacroOverview | null;
  market_odds_evidence?: MarketOddsEvidenceViewModel | null;
  llm_audits: ReportLLMAuditSummary[];
}
