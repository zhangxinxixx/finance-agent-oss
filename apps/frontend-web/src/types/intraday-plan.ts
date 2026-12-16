// Frozen JSON retains Decimal values as numbers or decimal strings.
export type AdsNumber = number | string | null;
export type ActionState =
  | "CANDIDATE_ACTIONABLE" | "PATTERN_CONFIRMED_PRICE_MISSED" | "WAITING_FOR_SETUP"
  | "POSITION_MANAGEMENT" | "EVENT_PAUSE_WINDOW" | "WAIT_H1_RECOVERY"
  | "SESSION_CLOSED_OR_QUIET" | "DATA_SUSPENDED" | "NO_TRADE";

export interface BatchSlot {
  batch_id: string;
  sequence_no: number;
  slot_code: string;
  as_of: string;
}
interface Batch extends BatchSlot {
  macro_bias?: string;
  h4_trend?: string;
  h1_regime?: string;
  h1_protection_price?: AdsNumber;
  h1_recovery_price?: AdsNumber;
  allowed_direction?: string;
  cme_trade_date?: string | null;
  cme_edition?: string | null;
  cme_sync_basis?: AdsNumber;
  intraday_range_extended?: boolean;
  input_manifest_hash?: string;
}
export interface ExecutionNumbers {
  live_spot_price?: AdsNumber;
  live_quote_at?: string | null;
  entry_zone_low?: AdsNumber;
  entry_zone_high?: AdsNumber;
  worst_acceptable_price?: AdsNumber;
  stop_price?: AdsNumber;
  tp1_price?: AdsNumber;
  tp2_price?: AdsNumber;
  stop_distance_usd?: AdsNumber;
  estimated_cost_usd_per_oz?: AdsNumber;
  planned_rr_at_mid?: AdsNumber;
  planned_rr_at_worst?: AdsNumber;
  live_rr?: AdsNumber;
  live_rr_at_latest_spot?: AdsNumber;
  priority_2r?: boolean | null;
}
interface Expiry {
  valid_until?: string | null;
  event_pause_start?: string | null;
  event_at?: string | null;
  stop_price?: AdsNumber;
  stop_basis?: string;
  h1_protection_level?: AdsNumber;
}
export interface Playbook {
  opportunity_id: string;
  anchor_zone_id?: string;
  direction?: string;
  role_rank?: string;
  primary_strategy?: string;
  confirmation_strategy?: string | null;
  confirmation_15m?: string;
  trigger_5m?: string;
  confirm_15m_closed_at?: string | null;
  trigger_5m_closed_at?: string | null;
  ema26_15m?: AdsNumber;
  lifecycle_status?: string;
  price_status?: string;
  execution_numbers?: ExecutionNumbers;
  invalidation_and_expiry?: Expiry;
}
interface Position {
  position_id: string;
  opportunity_id: string;
  direction?: string;
  strategy_day?: string;
  opened_at?: string;
  status?: string;
  entry_price?: AdsNumber;
  initial_stop_price?: AdsNumber;
  initial_r_usd?: AdsNumber;
  current_stop_price?: AdsNumber;
  tp1_price?: AdsNumber;
  tp2_price?: AdsNumber;
  tp1_hit_at?: string | null;
  remaining_weight?: AdsNumber;
  realized_r?: AdsNumber;
  manual_fill_json?: Record<string, unknown> | null;
}
export interface DecisionCard {
  pa_analysis?: IntradayPaAnalysis | null;
  action_now: { state: ActionState; label?: string; recovery_level?: AdsNumber; is_trade_instruction: false };
  what_changed?: {
    previous_settlement?: { opportunity_id: string; lifecycle_status: string; audit_note?: string | null }[];
    new_evidence?: string[];
    traversed_levels?: string[];
  };
  current_judgment?: {
    macro_bias?: string; dominant_driver?: string | null; revision_triggers?: string[];
    h4_trend?: string; h4_major_obstacle?: AdsNumber;
    h1_regime?: string; h1_protection_level?: AdsNumber; h1_recovery_level?: AdsNumber;
    allowed_direction?: string; intraday_range_extended?: boolean;
  };
  playbooks: Playbook[];
  invalidation_and_expiry?: Expiry;
  active_position?: Position | null;
}
export interface IntradayPaCandle {
  close_at: string;
  open: number;
  high: number;
  low: number;
  close: number;
}
export interface IntradayPaFrame {
  timeframe: "1w" | "1d" | "4h" | "1h" | "15m" | "5m";
  source: string | null;
  bar_count: number | null;
  first_close_at: string | null;
  last_close_at: string | null;
  judgment: string | null;
  evidence: string[];
  missing_reason: string | null;
  candles: IntradayPaCandle[];
  confirmations: {
    opportunity_id: string;
    direction: string | null;
    state: "confirmed" | "waiting" | "inactive";
    closed_at: string | null;
  }[];
}
export interface IntradayPaAnalysis {
  schema_version: "intraday_plan.pa.v1";
  batch_id: string;
  as_of: string;
  origin: "frozen" | "historical_projection" | "verified_archive";
  timeframes: IntradayPaFrame[];
}
export interface ActiveLevelInteraction {
  level_id: string;
  zone_low: AdsNumber;
  zone_high: AdsNumber;
  initial_role?: string;
  state?: string;
  touch_count?: number;
  published_at?: string | null;
  first_touched_at?: string | null;
  state_changed_at?: string | null;
}
export interface OptionPriceMap {
  bulletin_trade_date?: string | null;
  edition?: string | null;
  underlying_gc_contract?: string | null;
  sync_basis?: { status: string; reason_code?: string | null; basis_usd?: AdsNumber };
  observed_strikes?: {
    expiry?: string | null; strike: AdsNumber; call_oi?: AdsNumber; put_oi?: AdsNumber;
    delta_oi?: AdsNumber; volume?: AdsNumber; pnt?: { CALL?: AdsNumber; PUT?: AdsNumber } | null;
  }[];
  calculated_spot_zones?: {
    expiry?: string | null; role: string; strike: AdsNumber; mapped_spot_band?: AdsNumber[];
    mapped_spot_price?: AdsNumber; state?: string;
  }[];
  estimated_gamma?: {
    gamma_flip_gc_proxy?: AdsNumber; gamma_flip_spot_proxy?: AdsNumber;
    pin_zone?: { expiry?: string | null; strike: AdsNumber }[];
    method?: string | null; assumption_note?: string; dealer_position_unknown?: boolean;
  } | null;
  level_interactions?: {
    active_levels?: ActiveLevelInteraction[];
  } | null;
}
export interface LiveQuoteProjection {
  latest_spot_price: number | null;
  latest_spot_closed_at: string | null;
  source: string | null;
  opportunity_id: string | null;
  live_rr_at_latest_spot: number | null;
  price_status: string;
}
interface ResearchResponse {
  asset: "XAUUSD";
  is_trade_instruction: false;
}
export interface IntradayPlanLatestResponse extends ResearchResponse {
  schema_version: "intraday_plan.latest_ads.v1";
  status: "available" | "partial" | "empty";
  reason_code: string | null;
  strategy_day: string | null;
  current_batch: (Batch & { day_timeline: BatchSlot[] }) | null;
  decision_card: DecisionCard;
  option_price_map: OptionPriceMap | null;
  live_quote_projection: LiveQuoteProjection;
  cost_assumption: { estimated_cost_usd_per_oz: number };
  data_quality: { status: string; reason_code?: string | null; checked_at?: string };
}
export interface FrozenBatch extends Batch {
  decision_card: DecisionCard;
  option_price_map: OptionPriceMap | null;
  previous_settlement: Record<string, unknown>;
}
export interface IntradayPlanByDayResponse extends ResearchResponse {
  schema_version: "intraday_plan.by_day_ads.v1";
  strategy_day: string;
  batches: FrozenBatch[];
  opportunities: (Pick<Playbook, "opportunity_id" | "anchor_zone_id" | "direction" | "role_rank" |
    "primary_strategy" | "confirmation_strategy" | "lifecycle_status" | "confirm_15m_closed_at" | "trigger_5m_closed_at"> &
    Pick<ExecutionNumbers, "entry_zone_low" | "entry_zone_high" | "worst_acceptable_price" | "stop_price" |
      "tp1_price" | "tp2_price" | "planned_rr_at_mid" | "planned_rr_at_worst"> &
    { estimated_cost_usd?: AdsNumber; valid_until?: string; trigger_reference_price?: AdsNumber;
      invalidation_rule_json?: Record<string, unknown>; created_batch_id?: string; last_updated_batch_id?: string })[];
  positions: Position[];
  visibility_summary: { snapshot_key: string; batch_id: string; as_of: string; opportunity_id?: string | null;
    visibility_kind: string; input_manifest_hash: string; macro_visibility_json: Record<string, unknown>;
    cme_visibility_json: Record<string, unknown>; market_bars_hash_json: Record<string, unknown> }[];
}
