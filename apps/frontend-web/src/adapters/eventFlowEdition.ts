import type { EventFlowEdition } from "@/types/event-flow";
import { ApiError, fetchJson } from "./apiClient";

const fields = ["date", "run_id", "as_of"] as const;

export function eventEditionIssue(error: Error | null) {
  if (!(error instanceof ApiError)) return null;
  if (error.status === 404) return "未找到指定日期或批次的事件快照。";
  if (error.status === 409) return "归档批次与登记信息或截止时间不一致，无法读取这版事件。";
  if (error.status === 422) return "请核对归档日期、批次和截止时间。指定批次或截止时间时须带上日期。";
  return null;
}

export function eventEditionFromSearch(search: URLSearchParams): EventFlowEdition | undefined {
  const edition: EventFlowEdition = {};
  for (const key of fields) {
    const value = search.get(key);
    if (value !== null) edition[key] = value;
  }
  return Object.keys(edition).length ? edition : undefined;
}

export function withEventEdition(path: string, edition?: EventFlowEdition | null): string {
  if (!edition) return path;
  const [pathname, current] = path.split("?");
  const params = new URLSearchParams(current);
  for (const key of fields) {
    const value = edition[key];
    if (value !== undefined) params.set(key, value);
  }
  return params.size ? `${pathname}?${params}` : pathname;
}

export async function fetchEventEditionJson<T>(path: string, init?: RequestInit, edition?: EventFlowEdition) {
  const body = await fetchJson<T & Partial<Record<keyof EventFlowEdition, string | null>>>(withEventEdition(path, edition), init);
  if (edition && ((edition.date !== undefined && body.date !== edition.date)
    || (edition.run_id !== undefined && body.run_id !== edition.run_id)
    || (edition.as_of !== undefined && !body.as_of))) {
    throw new Error("返回的事件快照与指定批次不一致");
  }
  return body;
}
