/** Saved backend projection only. Legacy GoldFact is deliberately a separate channel. */
export type QualityStatus = 'passed' | 'partial' | 'failed' | 'unknown';
export type EvidenceEligibility = 'eligible' | 'ineligible' | 'unknown' | 'unavailable' | 'historical' | 'expired';
export type CollectionStatus = 'current' | 'historical' | 'expired' | 'invalidated' | 'unknown';
export type ImpactLabel = 'bullish' | 'bearish' | 'mixed' | 'unknown';
export type PriceResponse = 'confirmed' | 'not_realized' | 'contradicted' | 'mixed' | 'unknown';
export interface ResearchEvidenceBinding {
  run_id: string; snapshot_id: string; research_version: string; rule_version: string; scope: string;
  as_of: string; valid_until: string;
}
export interface ResearchEvidenceItem {
  evidence_id: string; source_id: string; source_version: string;
  observed_at: string | null; observation_period: string | null; published_at: string | null;
  available_at: string | null; ingested_at: string | null; unit: string | null; comparison_window: string | null;
  applicable_horizons: string[]; quality_status: QualityStatus; raw_quality_status: string | null;
  eligibility: EvidenceEligibility; missing_reason: string | null;
  source_refs: Array<{ reference_id: string; source_id: string; source_version: string; locator: string | null }>;
}
export interface ProjectedResearchConclusion {
  conclusion_id: string; judgment: string | null; quality_status: QualityStatus; raw_quality_status: string | null;
  stored_eligibility: EvidenceEligibility; validity_status: CollectionStatus;
  dependencies: Array<{ evidence_id: string; requirement: 'required' | 'optional' }>;
  stored_impact_label: ImpactLabel; effective_impact_label: ImpactLabel | 'unavailable';
  impact_horizon: string; impact_mechanism: string | null; price_response: PriceResponse;
  counterevidence: string[]; next_verification: string | null; display_eligible: boolean;
  block_reason_codes: string[]; warning_reason_codes: string[]; execution_allowed: false;
}
export interface ResearchEvidenceProjection {
  schema_version: 'research_evidence_projection.v1'; status: 'available' | 'mismatched' | 'unavailable';
  binding_status: 'matched' | 'mismatched' | 'unavailable'; selected_identity: ResearchEvidenceBinding | null;
  evaluation_at: string | null; collection_status: CollectionStatus | null; reason_codes: string[];
  evidence: ResearchEvidenceItem[]; conclusions: ProjectedResearchConclusion[];
  source_verification: 'not_performed'; execution_allowed: false;
}
export type NormalizedResearchEvidence = Readonly<{
  channel: 'saved_research_projection'; schema_parsed: boolean; projection: ResearchEvidenceProjection;
}>;
