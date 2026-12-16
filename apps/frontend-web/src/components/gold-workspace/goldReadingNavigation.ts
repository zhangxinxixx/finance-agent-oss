import type { GoldTopicGroup, GoldWorkspace } from "@/types/gold-workspace";
import type { ResultIdentity } from "@/types/result-identity";
import type { StrategyNavigationState } from "@/components/strategy/strategyNavigation";

/** Browser history carries an already-read DTO; it never grants current validity. */
export interface GoldReadingContext {
  workspace: GoldWorkspace;
  scrollTop: number;
  expandedSections: string[];
  topicGroup: GoldTopicGroup;
  focusLabel: string | null;
  locationSearch?: string;
}

const object = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const groups: GoldTopicGroup[] = ["changes", "macro", "funds", "price", "risk"];
const DETAILS_KEY_PREFIX = "gold-details:v1";

function normalizeDetailLabel(value: string | null | undefined): string {
  return (value ?? "").replace(/\s+/g, " ").trim();
}

function detailSummary(details: HTMLDetailsElement): string {
  return normalizeDetailLabel(Array.from(details.children).find(child => child.tagName === "SUMMARY")?.textContent);
}

function stableMarker(element: Element): string | null {
  if (!(element instanceof HTMLElement)) return null;
  if (element.id) return `id=${encodeURIComponent(element.id)}`;
  const topic = element.getAttribute("data-gold-topic") ?? element.getAttribute("data-topic");
  if (topic) return `topic=${encodeURIComponent(topic)}`;
  const factor = element.getAttribute("data-gold-factor");
  if (factor) return `factor=${encodeURIComponent(factor)}`;
  return null;
}

function detailBase(details: HTMLDetailsElement): string {
  if (details.id) return `detail-id=${encodeURIComponent(details.id)}`;
  return `detail-summary=${encodeURIComponent(detailSummary(details))}`;
}

function stableAncestors(details: HTMLDetailsElement): Element[] {
  const ancestors: Element[] = [];
  let cursor = details.parentElement;
  while (cursor) {
    if (cursor.classList.contains("gold-workspace")) break;
    if (stableMarker(cursor)) ancestors.unshift(cursor);
    cursor = cursor.parentElement;
  }
  return ancestors;
}

function nearestStableAncestor(details: HTMLDetailsElement): Element | null {
  let cursor = details.parentElement;
  while (cursor) {
    if (cursor.classList.contains("gold-workspace")) return null;
    if (stableMarker(cursor)) return cursor;
    cursor = cursor.parentElement;
  }
  return null;
}

/**
 * Return a DOM-independent identity for a research disclosure.
 *
 * The old implementation used the position in querySelectorAll("details").
 * That position changes when the live strategy disclosure is absent in a
 * frozen reading. IDs and data keys anchor the path to the research section,
 * while the same-label ordinal handles repeated point/factor disclosures.
 */
export function goldDetailsKey(details: HTMLDetailsElement): string {
  const base = detailBase(details);
  const container = nearestStableAncestor(details);
  const siblings = Array.from((container ?? details.closest(".gold-workspace") ?? details.parentElement)?.querySelectorAll("details") ?? [])
    .filter(candidate => candidate instanceof HTMLDetailsElement
      && detailBase(candidate) === base
      && nearestStableAncestor(candidate) === container);
  const ordinal = Math.max(0, siblings.indexOf(details));
  const path = stableAncestors(details).map(stableMarker).filter((value): value is string => Boolean(value));
  return [DETAILS_KEY_PREFIX, ...path, `${base}#${ordinal}`].join("/");
}

/** Match both new stable keys and contexts written by the previous index scheme. */
export function shouldRestoreGoldDetail(expandedSections: readonly string[], key: string, summary: string): boolean {
  if (expandedSections.includes(key)) return true;
  const normalized = normalizeDetailLabel(summary);
  return expandedSections.some(saved => {
    if (saved.startsWith(`${DETAILS_KEY_PREFIX}/`)) return false;
    const separator = saved.indexOf(":");
    if (separator > 0 && /^\d+$/.test(saved.slice(0, separator))) {
      const savedSummary = normalizeDetailLabel(saved.slice(separator + 1));
      if (savedSummary !== normalized) return false;
      // Preserve old snapshots even when a conditional live disclosure moved
      // the index. Same-label duplicates may all reopen, which is safer than
      // hiding the saved research behind an obsolete position.
      return true;
    }
    // A few early frozen contexts stored only the visible summary label.
    const legacySummary = normalizeDetailLabel(saved);
    return Boolean(legacySummary) && (legacySummary === normalized
      || normalized.includes(legacySummary) || legacySummary.includes(normalized));
  });
}

/** Open saved disclosures. Returns the number of matching nodes for retry diagnostics. */
export function restoreGoldDetails(root: Element, expandedSections: readonly string[]): number {
  let matched = 0;
  root.querySelectorAll<HTMLDetailsElement>("details").forEach((details) => {
    if (!shouldRestoreGoldDetail(expandedSections, goldDetailsKey(details), detailSummary(details))) return;
    details.open = true;
    matched += 1;
  });
  return matched;
}

export function readGoldReadingContext(value: unknown): GoldReadingContext | null {
  const raw = object(value), data = object(raw.workspace), research = object(data.research);
  const horizons = object(research.horizons), plan = research.trade_plan;
  if (data.schema_version !== "gold_workspace.v1" || typeof data.generated_at !== "string"
    || !["current", "historical", "unavailable"].includes(String(research.status))
    || !Array.isArray(data.factors) || !Array.isArray(data.warnings) || !object(data.price).key
    || !Array.isArray(research.topics) || !Array.isArray(research.key_levels)
    || !horizons.short_term || !horizons.long_term || !data.cme_structure || !data.environment_watch
    || (plan !== null && (!Array.isArray(object(plan).scenarios) || !Array.isArray(object(plan).attention_points)))) return null;
  return {
    workspace: data as unknown as GoldWorkspace,
    scrollTop: typeof raw.scrollTop === "number" && Number.isFinite(raw.scrollTop) ? Math.max(0, raw.scrollTop) : 0,
    expandedSections: Array.isArray(raw.expandedSections) ? raw.expandedSections.filter((item): item is string => typeof item === "string") : [],
    topicGroup: groups.find(group => group === raw.topicGroup) ?? "changes",
    focusLabel: typeof raw.focusLabel === "string" ? raw.focusLabel : null,
    ...(typeof raw.locationSearch === "string" ? { locationSearch: raw.locationSearch } : {}),
  };
}

export function captureGoldReadingContext(data: GoldWorkspace, link: HTMLElement): GoldReadingContext {
  const root = link.closest(".gold-workspace");
  const selected = root?.querySelector("[data-gold-group][aria-pressed='true']")?.getAttribute("data-gold-group");
  return {
    workspace: data,
    scrollTop: link.closest(".app-content")?.scrollTop ?? (typeof window === "undefined" ? 0 : window.scrollY ?? 0),
    expandedSections: Array.from(root?.querySelectorAll<HTMLDetailsElement>("details") ?? [])
      .filter(details => details.open)
      .map(details => goldDetailsKey(details)),
    topicGroup: groups.find(group => group === selected) ?? "changes",
    focusLabel: link.textContent,
    locationSearch: typeof window === "undefined" ? "" : window.location?.search ?? "",
  };
}

export function restoreGoldReadingScroll(root: Element, scrollTop: number): void {
  const scroller = root.closest(".app-content") ?? window;
  scroller.scrollTo({ top: scrollTop, left: 0 });
}

export function goldStrategyNavigation(context: GoldReadingContext): StrategyNavigationState {
  const r = context.workspace.research;
  return {
    goldWorkspaceResult: context,
    strategySource: {
      source: "dashboard", returnTo: "/dashboard", returnLabel: "返回同一研究工作台", label: "黄金工作台研究",
      reportType: null, tradeDate: r.trade_date, asOf: r.as_of, runId: r.run_id, snapshotId: r.snapshot_id,
      reportId: r.report_id, authority: r.authority, publishAllowed: r.publish_allowed, sourceRefs: [],
      // Workspace v1 supplies research identity, not formal authority/receipt identity.
      sourceResultIdentity: null,
    },
  };
}

export function compareGoldReportResearch(context: GoldReadingContext, target: {
  report_id: string; run_id: string | null; snapshot_id: string | null; trade_date: string | null;
}): string {
  const source = context.workspace.research;
  const fields = ["report_id", "run_id", "snapshot_id", "trade_date"] as const;
  if (fields.some(field => source[field] && target[field] && source[field] !== target[field])) return "详情与来源研究不同，分别阅读，不拼接结论。";
  if (fields.every(field => source[field] && target[field])) return "报告与来源研究字段一致；发布资格和当前有效性仍以报告详情为准。";
  return "报告与来源身份尚未完整核验，不把相同日期当作同一研究。";
}

export function compareGoldStrategyResearch(context: GoldReadingContext, current?: ResultIdentity | null) {
  if (current?.schema_version === "gold_result_identity.v1") {
    const head = current.effective_baseline;
    if (head?.verification_status === "verified" && head.run_id && context.workspace.research.run_id
      && head.run_id !== context.workspace.research.run_id) {
      return { label: "不同研究", tone: "warn" as const, detail: "当前已核验基线与来源研究 run 不同；当前策略独立展示，不能沿用来源结论。" };
    }
  }
  return { label: "无法核验", tone: "warn" as const, detail: "工作台仅提供研究身份，缺少可比的正式 authority/receipt 身份；目标页读取最新策略，不能声称仍为同一有效研究。" };
}
