import { fetchJson } from "@/adapters/apiClient";
import type { IntradayPlanByDayResponse, IntradayPlanLatestResponse } from "@/types/intraday-plan";

export function normalizeIntradayLatest(dto: IntradayPlanLatestResponse) {
  if (dto.schema_version !== "intraday_plan.latest_ads.v1" || dto.asset !== "XAUUSD" || dto.is_trade_instruction !== false
    || !["available", "partial", "empty"].includes(dto.status)
    || !dto.decision_card?.action_now?.state || !Array.isArray(dto.decision_card.playbooks)
    || (dto.status !== "empty" && (!dto.strategy_day || !dto.current_batch?.batch_id || !Array.isArray(dto.current_batch.day_timeline)))) {
    throw new Error("日内计划版本或批次身份无法核验");
  }
  return dto;
}

export function normalizeIntradayDay(dto: IntradayPlanByDayResponse, day: string) {
  if (dto.schema_version !== "intraday_plan.by_day_ads.v1" || dto.asset !== "XAUUSD" || dto.is_trade_instruction !== false
    || dto.strategy_day !== day || !Array.isArray(dto.batches)) {
    throw new Error("封存批次与所选策略日不符");
  }
  return dto;
}

export async function fetchIntradayLatest(signal: AbortSignal) {
  return normalizeIntradayLatest(await fetchJson<IntradayPlanLatestResponse>(
    "/api/intraday-plan/latest?asset=XAUUSD", { signal },
  ));
}

export async function fetchIntradayDay(day: string, signal: AbortSignal) {
  return normalizeIntradayDay(await fetchJson<IntradayPlanByDayResponse>(
    `/api/intraday-plan/by-day?asset=XAUUSD&strategy_day=${encodeURIComponent(day)}`, { signal },
  ), day);
}
