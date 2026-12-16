import type {
  LiveStrategyAvailability,
  LiveStrategyInputGate,
  LiveStrategyMarket,
  LiveStrategyResponse,
  LiveStrategyStatus,
} from "@/types/live-strategy";
import { hasVerifiedGoldBaseline } from "@/types/live-strategy";
import { isKnownResultIdentity } from "@/types/result-identity";

/**
 * A live strategy response can remain on screen while its next read is in
 * flight.  That response is still useful for review, but it is not evidence
 * that the current market satisfies the same conditions.  Keep this state in
 * one presentation helper so the current page and daily scenario cards use
 * the same fail-closed rule.
 */
export type LiveStrategyTrustState = "current" | "refreshing" | "unavailable";

export function getLiveStrategyTrustState({
  isLoading,
  error,
}: {
  isLoading: boolean;
  error: Error | null;
}): LiveStrategyTrustState {
  if (isLoading) return "refreshing";
  if (error) return "unavailable";
  return "current";
}

export function isLiveStrategyCurrent(state: LiveStrategyTrustState): boolean {
  return state === "current";
}

/**
 * A same-head relationship is only displayable as trusted when both sides of
 * the identity carry their own verification and the effective authority is
 * ready.  The relationship field alone is additive metadata and must not
 * grant a green qualification pill to a malformed or partially verified
 * response.
 */
export function isLiveStrategyResultIdentityTrusted(
  identity: LiveStrategyResponse["result_identity"] | null | undefined,
): boolean {
  if (!identity || !isKnownResultIdentity(identity)) return false;
  return identity.relationship.status === "same_effective_head"
    && identity.subject.verification_status === "verified"
    && identity.effective_baseline?.verification_status === "verified"
    && identity.effective_baseline.authority_ready === true;
}

/**
 * A strategy status is only actionable when the read model carries the same
 * snapshot's usable market observation.  This is deliberately a narrow
 * presentation gate: it consumes the backend status and price as provided,
 * without deriving a trigger or recalculating any strategy condition.
 */
export function isLiveStrategyMarketUsable(
  market: Pick<LiveStrategyMarket, "status" | "price"> | null | undefined,
): boolean {
  return market?.status === "available"
    && typeof market.price === "number"
    && Number.isFinite(market.price);
}

/**
 * The backend live read model is evaluated at a server timestamp.  This
 * helper projects only its freshness contract into the UI so an old response
 * cannot remain eligible while a 30 second poll is paused or failing.
 *
 * `valid_until`/`server_time` are accepted when the API provides them.  The
 * current backend contract is equivalent to `closed_at + freshness_seconds <=
 * 10m`; a response without a canonical gate must carry one of those explicit
 * temporal fields or it is treated as missing evidence.  This keeps malformed
 * API responses from inheriting an old result's apparent eligibility.
 */
const CANONICAL_INPUT_MAX_AGE_SECONDS = 10 * 60;

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function asTimestamp(value: unknown): number | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const text = value.trim();
  // Backend timestamps are ISO-8601 with an explicit UTC offset.  Date.parse
  // accepts offset-less strings as local time, which would make the gate
  // depend on the browser timezone.
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})$/i.test(text)) return null;
  const parsed = Date.parse(text);
  return Number.isFinite(parsed) ? parsed : null;
}

function asFiniteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function gateFor(data: LiveStrategyResponse): LiveStrategyInputGate | null {
  const gate = asRecord(asRecord(data.data_quality).canonical_candle);
  return Object.keys(gate).length > 0 ? gate as LiveStrategyInputGate : null;
}

function hasTemporalEvidence(value: Record<string, unknown>, data: LiveStrategyResponse): boolean {
  const validUntil = value.valid_until ?? value.expires_at;
  if (validUntil !== undefined && validUntil !== null) return true;

  const closedAt = value.closed_at ?? value.input_cutoff;
  if (closedAt !== undefined && closedAt !== null) return true;

  const serverTime = value.server_time;
  const freshness = asFiniteNumber(value.freshness_seconds) ?? data.live_market.freshness_seconds;
  if (serverTime !== undefined && serverTime !== null && freshness !== null) return true;
  // A bare live_market timestamp is only an observation field.  It cannot
  // create a freshness contract when the canonical gate and data_quality
  // contain no explicit temporal evidence.
  return false;
}

function optionalTimestamp(value: unknown): { present: boolean; value: number | null } {
  if (value === undefined || value === null) return { present: false, value: null };
  return { present: true, value: asTimestamp(value) };
}

export interface LiveStrategyFreshness {
  fresh: boolean;
  reason: "available" | "expired" | "missing" | "unavailable";
  validUntil: number | null;
  freshnessSeconds: number | null;
}

export function getLiveStrategyFreshness(
  data: LiveStrategyResponse,
  now = Date.now(),
): LiveStrategyFreshness {
  const gate = gateFor(data);
  const quality = asRecord(data.data_quality);
  // A producer may expose the temporal contract at data_quality level while
  // older clients do not yet emit canonical_candle.  That is safe only when
  // the contract is explicit; a bare market status is not enough evidence.
  const contract = gate ?? quality;
  if (!hasTemporalEvidence(contract, data) && !hasTemporalEvidence(quality, data)) {
    return { fresh: false, reason: "missing", validUntil: null, freshnessSeconds: null };
  }
  const status = typeof contract.status === "string" ? contract.status : data.live_market.status;
  const gateReady = gate ? contract.ready === true : contract.ready !== false;
  if (status !== "available" || !gateReady) {
    return { fresh: false, reason: "unavailable", validUntil: null, freshnessSeconds: asFiniteNumber(contract.freshness_seconds) };
  }

  const validUntilRaw = contract.valid_until ?? contract.expires_at ?? quality.valid_until ?? quality.expires_at;
  const explicitValidUntil = optionalTimestamp(validUntilRaw);
  if (explicitValidUntil.present && explicitValidUntil.value === null) {
    return { fresh: false, reason: "missing", validUntil: null, freshnessSeconds: null };
  }
  const maxAgeRaw = contract.max_age_seconds ?? quality.max_age_seconds;
  const maxAgeSeconds = maxAgeRaw === undefined || maxAgeRaw === null
    ? CANONICAL_INPUT_MAX_AGE_SECONDS
    : asFiniteNumber(maxAgeRaw);
  if (maxAgeSeconds === null || maxAgeSeconds < 0) {
    return { fresh: false, reason: "missing", validUntil: null, freshnessSeconds: null };
  }
  if (explicitValidUntil.value !== null) {
    return {
      fresh: now < explicitValidUntil.value,
      reason: now < explicitValidUntil.value ? "available" : "expired",
      validUntil: explicitValidUntil.value,
      freshnessSeconds: asFiniteNumber(contract.freshness_seconds) ?? data.live_market.freshness_seconds,
    };
  }

  const initialFreshness = asFiniteNumber(contract.freshness_seconds) ?? data.live_market.freshness_seconds;
  const serverTimeRaw = contract.server_time ?? quality.server_time;
  const serverTime = optionalTimestamp(serverTimeRaw);
  if (serverTime.present && serverTime.value === null) {
    return { fresh: false, reason: "missing", validUntil: null, freshnessSeconds: null };
  }
  const closedAtRaw = contract.closed_at
    ?? contract.input_cutoff
    ?? quality.closed_at
    ?? quality.input_cutoff
    ?? data.live_market.timestamps.canonical_closed_at;
  const closedAt = optionalTimestamp(closedAtRaw);
  if (closedAt.present && closedAt.value === null) {
    return { fresh: false, reason: "missing", validUntil: null, freshnessSeconds: null };
  }
  if (initialFreshness !== null && initialFreshness < 0) {
    return { fresh: false, reason: "missing", validUntil: null, freshnessSeconds: null };
  }
  const serverEpoch = serverTime.value;
  const closedEpoch = closedAt.value;
  const currentFreshness = closedEpoch !== null
    ? Math.max(0, (now - closedEpoch) / 1000)
    : initialFreshness !== null && serverEpoch !== null
      ? initialFreshness + Math.max(0, (now - serverEpoch) / 1000)
      : initialFreshness;
  const validUntil = closedEpoch !== null
    ? closedEpoch + maxAgeSeconds * 1000
    : serverEpoch !== null
      ? serverEpoch + Math.max(0, maxAgeSeconds - (initialFreshness ?? 0)) * 1000
      : null;
  if (currentFreshness === null || validUntil === null) {
    return { fresh: false, reason: "missing", validUntil, freshnessSeconds: currentFreshness };
  }
  return {
    fresh: currentFreshness <= maxAgeSeconds && now < validUntil,
    reason: currentFreshness <= maxAgeSeconds && now < validUntil ? "available" : "expired",
    validUntil,
    freshnessSeconds: currentFreshness,
  };
}

export function isLiveStrategyFresh(data: LiveStrategyResponse | null | undefined, now = Date.now()): boolean {
  if (!data) return false;
  return getLiveStrategyFreshness(data, now).fresh;
}

export function getDisplayLiveStrategyStatus({
  status,
  availability,
  dataReady,
  market,
  trustState,
  goldBaselineVerified,
}: {
  status: LiveStrategyStatus;
  availability: LiveStrategyAvailability;
  dataReady: boolean;
  market: Pick<LiveStrategyMarket, "status" | "price"> | null | undefined;
  trustState: LiveStrategyTrustState;
  goldBaselineVerified: boolean;
}): LiveStrategyStatus {
  // This is a presentation-only gate. It never mutates or persists the
  // backend response; the original strategy_status remains available in the
  // evidence view for provenance.
  if (![
    "WAITING",
    "WATCHING",
    "ARMED",
    "TRIGGERED",
    "SUSPENDED_DATA",
  ].includes(status)) return "SUSPENDED_DATA";
  if (trustState !== "current" || availability !== "available" || !dataReady) return "SUSPENDED_DATA";
  if (!isLiveStrategyMarketUsable(market)) return "SUSPENDED_DATA";
  if (!goldBaselineVerified) return "WAITING";
  return status;
}

export interface LiveStrategyQualification {
  blocked: boolean;
  displayStatus: LiveStrategyStatus;
  reason: string | null;
}

/** Projects existing request, baseline and result-relationship checks into UI copy. */
export function getLiveStrategyQualification(
  data: LiveStrategyResponse,
  trustState: LiveStrategyTrustState,
  goldBaselineVerified = hasVerifiedGoldBaseline(data.data_quality.gold_baseline),
  now = Date.now(),
): LiveStrategyQualification {
  const fresh = isLiveStrategyFresh(data, now);
  const freshness = getLiveStrategyFreshness(data, now);
  const displayStatus = getDisplayLiveStrategyStatus({
    status: data.strategy_status,
    availability: data.status,
    dataReady: data.feasibility.data_ready && fresh,
    market: data.live_market,
    trustState,
    goldBaselineVerified,
  });
  let reason: string | null = null;
  if (trustState !== "current") reason = liveStrategyTrustLabel(trustState);
  else if (data.status !== "available" || !data.feasibility.data_ready || !isLiveStrategyMarketUsable(data.live_market) || !fresh) {
    reason = data.status !== "available" || !data.feasibility.data_ready || !isLiveStrategyMarketUsable(data.live_market)
      ? "行情数据不可用，当前条件无法核验"
      : freshness.reason === "expired"
        ? "行情数据已超过有效截止时间，当前条件无法核验"
        : "行情有效性未提供，当前条件无法核验";
  } else if (!goldBaselineVerified) {
    reason = data.data_quality.gold_baseline.status === "invalid"
      ? "黄金日结基线已失效，核验失败"
      : "黄金日结基线缺失或未核验，等待核验";
  } else if (data.result_identity?.relationship.status === "different_result") {
    reason = "结果身份不匹配，当前结果与有效基线属于不同结果";
  } else if (!isLiveStrategyResultIdentityTrusted(data.result_identity)) {
    reason = "结果身份未核验，等待确认同一有效基线";
  } else if (displayStatus === "SUSPENDED_DATA") {
    reason = "后端策略数据暂停，当前条件无法核验";
  }
  return {
    blocked: reason !== null,
    displayStatus: reason !== null && displayStatus !== "SUSPENDED_DATA" ? "WAITING" : displayStatus,
    reason,
  };
}

export interface DashboardStrategyPresentation {
  dataGateBlocked: boolean;
  ready: boolean;
  displayStatus: LiveStrategyStatus;
}

/**
 * The dashboard has to use the same availability gate as the strategy page.
 * This only controls presentation; it never changes the backend response or
 * decides whether a trigger exists.
 */
export function getDashboardStrategyPresentation({
  data,
  trustState,
  goldBaselineVerified,
}: {
  data: LiveStrategyResponse | null | undefined;
  trustState: LiveStrategyTrustState;
  goldBaselineVerified: boolean;
}): DashboardStrategyPresentation {
  const dataGateBlocked = !data
    || trustState !== "current"
    || data.status !== "available"
    || !data.feasibility.data_ready
    || !isLiveStrategyMarketUsable(data.live_market);
  const displayStatus = data
    ? getDisplayLiveStrategyStatus({
        status: data.strategy_status,
        availability: data.status,
        dataReady: data.feasibility.data_ready,
        market: data.live_market,
        trustState,
        goldBaselineVerified,
      })
    : "SUSPENDED_DATA";
  return {
    dataGateBlocked,
    ready: Boolean(data && !dataGateBlocked && goldBaselineVerified && data.feasibility.execution_ready),
    displayStatus,
  };
}

export function liveStrategyTrustLabel(state: LiveStrategyTrustState): string {
  if (state === "refreshing") return "正在刷新，当前条件无法核验";
  if (state === "unavailable") return "刷新失败，当前条件无法核验";
  return "本次读取成功";
}

export function liveStrategyTrustMessage(state: LiveStrategyTrustState): string {
  if (state === "refreshing") return "前端当前核验状态已暂停。保留上次成功结果供复盘；刷新完成前不把旧触发、价格或风险条件当作当前判断。";
  if (state === "unavailable") return "前端当前核验状态已暂停。保留上次成功结果供复盘；当前请求失败，不把旧触发、价格或风险条件当作当前判断。";
  return "已读取策略结果；行情、分析与参考资格须分别核对。";
}

export function liveStrategyScenarioStatusLabel(value: string | null | undefined): string {
  const labels: Record<string, string> = {
    watching: "观察中",
    armed: "待确认",
    ready: "条件已就绪",
    triggered: "已触发",
    blocked: "数据阻断",
    blocked_data: "数据阻断",
    blocked_rr: "收益风险阻断",
    unavailable: "不可用",
  };
  return labels[value ?? ""] ?? "状态未知";
}
