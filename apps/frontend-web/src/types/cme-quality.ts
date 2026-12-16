export type CMEQualityIdentity = { snapshot_id: string; trade_date: string; record_kind: "observation" | "research" };
export type CMEQualityPhase = "PRELIMINARY" | "FINAL";
export type CMEQualitySource = {
  role: "current" | "observation"; binding_id: string | null; evidence_id: string | null;
  source_raw_id: string | null; raw_sha256: string | null; selection_fingerprint: string | null;
  source_generation: number | null; trade_date: string; report_date: string; source_phase: CMEQualityPhase;
  retrieved_at: string | null; available_at: string | null; input_known_at: string | null; persisted_at: string | null;
};
export type CMEStoredTotalCheck = {
  check_id: string; binding_id: string; evidence_id: string; scope: string; expiry: string;
  side: "CALL" | "PUT"; total_role: string; field_code: string;
  expected: number | null; actual: number | null; diff: number | null;
  status: "pass" | "fail" | "unknown"; reason: string | null; recorded_at: string;
};
export type CMEQualityContextV1 = CMEQualityIdentity & {
  schema_version: "cme_quality_context.v1";
  selected_oi_scope?: {
    expiries: string[];
    bulletin_oi: number;
    research_oi: number | null;
    outside_band_oi: number | null;
  } | null;
  scope: { namespace: "cme"; asset: "XAUUSD"; domain: "options"; product_code: "OG" };
  source_phase: CMEQualityPhase; sources: CMEQualitySource[];
  total: { availability: "provided" | "not_provided"; reason: "stored_binding_checks" | "binding_not_provided"; checks: CMEStoredTotalCheck[] };
  expiry: { availability: "provided" | "not_provided"; expiry_selection: Record<string, unknown> | null; inputs: {
    expiry_code: string; expiry_date: string | null; expiry_source: string | null; expiry_confidence: string | null;
    reference_trade_date: string | null; time_to_expiry_years: number | null; input_status: "recorded" | "not_provided";
  }[] };
  model: { availability: "provided" | "not_provided"; result_id: string | null; status: string | null;
    quality_status: "pass" | "fail" | "unknown" | null; schema_version: string | null; algorithm_version: string | null;
    source_phase: CMEQualityPhase | null; computed_at: string | null; input_known_at: string | null; persisted_at: string | null;
    recorded_conventions: Record<string, unknown> | null; black76_audit: Record<string, unknown> | null; model_qualification: "not_provided" };
  times: { source_available_at: string[]; result_computed_at: string | null; result_persisted_at: string | null;
    document_generated_at: string | null; document_persisted_at: string | null };
  current_eligibility: "not_evaluated"; execution_permission: false;
};
export type CMEQualityState = {
  data: CMEQualityContextV1 | null;
  status: "identity_missing" | "loading" | "available" | "empty" | "malformed" | "not_found" | "conflict" | "unavailable" | "error";
  isRefreshing: boolean; refreshFailed: boolean;
};
