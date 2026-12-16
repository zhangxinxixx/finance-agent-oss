export interface XauusdStructureFrame {
  timeframe: string;
  status: string;
  freshness: string;
  source: string;
  latest_close: string | null;
  latest_close_price?: number | null;
  stance_event_id?: string | null;
  bar_count?: number;
}

export interface XauusdStructureContextRole {
  role?: string;
  status?: string;
  reason?: string | null;
  snapshot_id?: string | null;
  persisted_at?: string | null;
  available_at?: string | null;
  items?: Array<Record<string, string | number | null>>;
  quality_status?: string | null;
  product_code?: string | null;
  result_status?: string | null;
  projection_status?: string | null;
  verifiable?: boolean;
}

export interface XauusdStructureResearch {
  status: string;
  model: string | null;
  provider: string | null;
  prompt_version: string | null;
  interpretation: string | null;
  failure_reason: string | null;
  requested_at: string | null;
  finished_at: string | null;
  formal_qualification: "not_granted";
  entry_permission: false;
  retryable?: boolean;
  context: {
    macro: XauusdStructureContextRole;
    cme: XauusdStructureContextRole;
    funding: XauusdStructureContextRole;
    model_explanation: { role?: string; status?: string };
    formal_qualification: { role?: string; status?: string; entry_permission?: false };
  };
}

export interface XauusdStructureEvidenceVersion {
  evidence_hash: string;
  evidence_version: number;
  available_at: string | null;
  research: XauusdStructureResearch;
}

export interface XauusdStructureEvent {
  event_id: string;
  kind: string;
  kind_label: string;
  direction: string;
  timeframe: string;
  lineage: string;
  swing_price: number;
  close_price?: number | null;
  swing_open_time: string;
  event_open_time: string;
  event_close_time: string;
  available_at: string;
  source: string;
  evidence_hash: string;
  evidence_version: number;
  trigger_basis: string;
  reversal_conditions: string[];
  entry_permission: false;
  formal_qualification: "not_granted";
  research: XauusdStructureResearch;
  evidence_versions: XauusdStructureEvidenceVersion[];
}

export interface XauusdStructureRead {
  schema_version: "xauusd_structure_read.v1";
  asset: "XAUUSD";
  source_family: string;
  view?: "current" | "historical";
  historical_review?: boolean;
  collection_current?: boolean;
  collection_window_open?: boolean | null;
  head_as_of?: string | null;
  eligibility?: {
    research: { status: "not_granted"; entry_permission: false; reason: string };
    formal_live_strategy: { status: "separate_gate"; verifiable: false; reason: string };
  };
  as_of: string | null;
  scanned_at: string | null;
  status: string;
  freshness: string;
  stance: string;
  stance_label: string;
  structure_stance: string;
  structure_stance_label: string;
  reason: string;
  entry_permission: false;
  formal_qualification: "not_granted";
  qualification_note: string;
  timeframes: Record<string, XauusdStructureFrame>;
  higher_timeframe: {
    status?: string;
    follows_15m?: boolean;
    swing_price?: number | null;
    direction?: string;
    bar_close_time?: string | null;
  };
  background_4h: {
    status?: string;
    trend?: string | null;
    reason?: string | null;
    latest_swing?: { side?: string; price?: number | null; confirmed_at?: string | null } | null;
  };
  chart_boundary: {
    chart_symbol: string;
    chart_provider: string;
    system_source_family: string;
    same_source: false;
    same_clock: false;
    note: string;
  };
  events: XauusdStructureEvent[];
}
