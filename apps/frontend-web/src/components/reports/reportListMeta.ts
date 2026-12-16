import type { ReportIndexItem, ReportType } from "@/types/reports";
import { formatDateTime } from "@/lib/date";
import { researchTime } from "@/components/gold-workspace/goldPresentation";

export const SUPPORTED_REPORT_TYPES = [
  "gold_session_research",
  "gold_close_review",
  "gold_macro_weekly",
  "market_risk_weekly",
  "gold_policy_daily",
  "final_report",
  "macro_report",
  "gold_macro_daily",
  "weekly_context_revision",
  "options_report",
  "jin10_daily_report",
  "jin10_weekly_report",
  "jin10_positioning_report",
  "jin10_technical_levels_report",
  "jin10_oil_report",
  "jin10_fx_report",
  "jin10_market_observation_report",
  "observation_report",
  "observation_strategy_card",
  "market_commentary",
  "options_analysis",
  "strategy_card",
] as const satisfies readonly ReportType[];

export type SupportedReportType = (typeof SUPPORTED_REPORT_TYPES)[number];

export function isPeriodReview(family?: string | null) {
  return family === "gold_close_review_markdown" || family === "gold_macro_weekly_markdown";
}

const SUPPORTED_REPORT_TYPE_SET = new Set<string>(SUPPORTED_REPORT_TYPES);

export const CATEGORY_MAP: Record<string, { label: string; color: string; softColor?: string; borderColor?: string }> = {
  gold_policy_daily: { label: "黄金日结报告", color: "var(--important)" },
  market_commentary: { label: "市场评论", color: "var(--brand)" },
  options_analysis: { label: "期权数据报告", color: "var(--brand)" },
  strategy_card: { label: "策略卡归档", color: "var(--brand)" },
  gold_session_research: { label: "日内综合研判", color: "var(--brand)" },
  gold_close_review: { label: "黄金收盘复盘", color: "var(--brand)" },
  gold_macro_weekly: { label: "黄金宏观周报", color: "var(--brand)" },
  market_risk_weekly: { label: "市场风险周报", color: "var(--brand)" },
  final_report: { label: "综合报告", color: "#60a5fa" },
  macro_report: { label: "宏观流动性报告", color: "#38bdf8" },
  gold_macro_daily: { label: "黄金宏观日报", color: "var(--brand)" },
  weekly_context_revision: { label: "周报修订", color: "var(--important)" },
  options_report: { label: "期权分析", color: "#a78bfa" },
  jin10_daily_report: { label: "日报", color: "#f59e0b" },
  jin10_weekly_report: { label: "周报", color: "#14b8a6" },
  jin10_positioning_report: { label: "持仓报告", color: "#22c55e" },
  jin10_technical_levels_report: { label: "点位报告", color: "#60a5fa" },
  jin10_oil_report: { label: "原油报告", color: "#f97316" },
  jin10_fx_report: { label: "外汇报告", color: "#8b5cf6" },
  jin10_market_observation_report: { label: "市场观察", color: "#06b6d4" },
  observation_report: { label: "研究观察", color: "var(--warn)", softColor: "var(--warn-soft)", borderColor: "var(--warn-border)" },
  observation_strategy_card: { label: "观察策略卡", color: "var(--important)", softColor: "var(--important-soft)", borderColor: "var(--important-border)" },
};

const XAUUSD_REPORT_TYPES = new Set<string>([
  "gold_session_research",
  "gold_close_review",
  "gold_macro_weekly",
  "gold_macro_daily",
  "gold_policy_daily",
  "final_report",
  "macro_report",
  "weekly_context_revision",
  "jin10_daily_report",
  "jin10_weekly_report",
  "jin10_positioning_report",
  "jin10_technical_levels_report",
  "jin10_fx_report",
  "jin10_market_observation_report",
  "observation_report",
  "observation_strategy_card",
  "market_commentary",
  "strategy_card",
]);

const OIL_REPORT_TYPES = new Set<string>(["jin10_oil_report"]);
const FX_REPORT_TYPES = new Set<string>(["jin10_fx_report"]);

export function isSupportedReportType(value: string): value is SupportedReportType {
  return SUPPORTED_REPORT_TYPE_SET.has(value);
}

export function reportTypeLabel(value: string | null | undefined): string {
  const normalized = String(value ?? "").trim();
  return CATEGORY_MAP[normalized]?.label ?? (normalized ? "其他报告" : "未提供报告类型");
}

export function reportAssetLabel(value: string | null | undefined): string {
  if (value === "MARKET") return "跨市场";
  if (value === "OG") return "黄金期权（OG）";
  if (value === "OIL") return "原油（OIL）";
  if (value === "FX") return "美元 / 外汇（FX）";
  if (value === "XAUUSD") return "黄金现货（XAUUSD）";
  return value ? `未解释资产（${value}）` : "未提供资产";
}

export function shortRunId(value: string | null | undefined): string {
  if (!value) return "-";
  return value.length <= 12 ? value : `${value.slice(0, 8)}...${value.slice(-4)}`;
}

export function formatGeneratedAt(value: string | null | undefined): string {
  if (!value) return "—";
  return formatDateTime(value);
}

export function cmeBulletinLabel(phase: unknown): string | null {
  if (phase === "FINAL") return "CME 最终公告";
  if (phase === "PRELIMINARY") return "CME 初步公告";
  return null;
}

export function canOpenReport(item: ReportIndexItem): boolean {
  return item.available && (item.type === "options_report" || Boolean(getReportDetailId(item)));
}

export type ReportListStatusKey = "published" | "review" | "draft" | "archived" | "unknown";

export interface ReportListStatusMeta {
  key: ReportListStatusKey;
  label: string;
  color: string;
  softColor?: string;
  borderColor?: string;
  description: string;
  referenceOnly: boolean;
}

export function isObservationReport(item: Partial<ReportIndexItem>): boolean {
  return (
    item.type === "observation_report" ||
    item.type === "observation_strategy_card" ||
    item.family === "observation_report_markdown" ||
    item.family === "observation_strategy_card" ||
    item.authority === "observation_only" || item.output_mode === "observe" ||
    item.report_identity?.authority === "observation_only" || item.report_identity?.output_mode === "observe" ||
    item.publication_status === "observe" || item.report_identity?.publication_status === "observe"
  );
}

/** Presentation of backend facts only; this grants no publication or trading permission. */
export function getReportListStatus(item: Partial<ReportIndexItem>): ReportListStatusMeta {
  const identity = item.report_identity;
  const text = (value: unknown) => typeof value === "string" && value.trim() ? value.trim().toLowerCase() : null;
  const bool = (value: unknown) => typeof value === "boolean" ? value : null;
  const topPermission = bool(item.publish_allowed), identityPermission = bool(identity?.publish_allowed);
  const permission = topPermission ?? identityPermission;
  const authority = text(identity?.authority) ?? text(item.authority);
  const mode = text(identity?.output_mode) ?? text(item.output_mode);
  const review = text(identity?.review_status) ?? text(item.review_status);
  const lifecycle = text(item.lifecycle_status);
  const publicationStatus = text(identity?.publication_status) ?? text(item.publication_status);
  const observation = isObservationReport(item) || authority === "observation_only" || mode === "observe";
  const research = item.research_identity;
  const validity = research?.key_level_validity?.status;
  const historical = authority === "historical_only" || mode === "historical" || lifecycle === "archived" || validity === "historical";
  const published = lifecycle === "published";
  const notPublished = lifecycle === "draft" || lifecycle === "generated" || lifecycle === "snapshot_bound";
  const conflicts = [
    item.qualification_conflict === true,
    topPermission !== null && identityPermission !== null && topPermission !== identityPermission,
    ...(["authority", "output_mode", "review_status", "publication_status"] as const).map(key =>
      text(item[key]) !== null && text(identity?.[key]) !== null && text(item[key]) !== text(identity?.[key])),
    observation && (published || permission === true),
    ...(["report_id", "run_id", "snapshot_id", "trade_date"] as const).map(key =>
      Boolean(item[key] && research?.[key] && item[key] !== research[key])),
  ];
  const conflict = conflicts.some(Boolean);
  const unknownEnum = [
    lifecycle !== null && !["draft", "generated", "snapshot_bound", "needs_review", "published", "exported", "archived"].includes(lifecycle),
    review !== null && !["not_required", "pending", "approved", "rejected", "rerun", "blocked", "needs_review"].includes(review),
    authority !== null && !["observation_only", "historical_only", "research_candidate"].includes(authority),
    mode !== null && !["observe", "historical", "accepted", "candidate"].includes(mode)
      && !(mode === "research" && (item.family === "cme_options_research_markdown" || item.family === "gold_session_research_markdown" || isPeriodReview(item.family) || item.family === "market_risk_weekly_markdown")),
    publicationStatus !== null && !["accepted", "observe", "degraded"].includes(publicationStatus)
      && !(item.family === "market_risk_weekly_markdown" && publicationStatus === "not_published" && permission === false),
  ].some(Boolean);
  const restrictedData = ["partial", "unavailable", "degraded"].includes(text(item.data_status ?? item.status) ?? "");
  const needsReview = restrictedData || publicationStatus === "degraded" || lifecycle === "needs_review"
    || ["blocked", "needs_review", "pending", "rejected", "rerun"].includes(review ?? "");
  const permissionLabel = conflict ? "许可待核验（资格字段冲突）" : permission === true ? "获准发布" : permission === false ? "不可发布" : "许可未知";
  const publicationLabel = observation && published ? "发布状态冲突，待核验" : published ? "已发布" : notPublished && !historical ? "尚未发布" : "发布记录未知";
  const validityLabel = conflict ? "当前有效性待核验" : historical ? "仅供历史参考" : observation ? "观察稿，不代表当前信号"
    : validity === "active" ? "当前价位有效，不代表交易触发" : validity === "expired" ? "当前价位已失效" : "当前有效性未知";
  const description = [item.available === true ? "可读" : "内容未确认可读", permissionLabel, publicationLabel, validityLabel,
    unknownEnum ? "存在未解释资格状态" : null, restrictedData ? "报告数据需复核" : null].filter((value): value is string => value !== null).join(" · ");
  const referenceOnly = item.available !== true || conflict || unknownEnum || observation || historical || needsReview || permission !== true || !published || validity !== "active";
  const status = (key: ReportListStatusKey, label: string, color = "var(--warn)"): ReportListStatusMeta => ({
    key, label, color, description, referenceOnly,
  });
  if (conflict) return status("unknown", "资格冲突 · 待核验");
  if (historical) return status("archived", published ? "历史已发布" : "历史参考");
  if (observation) return status("review", permission === false ? "待复核 · 不可发布" : "研究观察 · 许可待核验");
  if (unknownEnum) return status("unknown", "资格未知");
  if (item.family === "market_risk_weekly_markdown" && notPublished && permission === false && review === "pending")
    return status("review", "研究稿 · 待复核");
  if ((item.family === "cme_options_research_markdown" || item.family === "gold_session_research_markdown" || isPeriodReview(item.family))
      && mode === "research" && permission === false
      && item.available === true && !needsReview && !published) return status("review", "仅供研究");
  if (permission === false || needsReview) return status("review", published ? "已发布 · 当前需复核" : permission === false ? "不可发布" : "待复核");
  if (published) return status("published", "已发布", "var(--up)");
  if (lifecycle === "draft") return status("draft", "草稿");
  return status("unknown", permission === true ? "获准发布 · 尚无发布记录" : "资格未知", "var(--fg-4)");
}

export function getReportDetailId(item: ReportIndexItem): string | null {
  if (item.report_id) return item.report_id;
  if (item.run_id) return item.run_id;
  return null;
}

export function getReportItemKey(item: ReportIndexItem, index: number): string {
  if (item.report_id) return JSON.stringify([item.type, "report", item.report_id]);
  if (item.run_id) return JSON.stringify([item.type, "run", item.trade_date, item.run_id]);
  // Two unbound rows cannot be assumed to represent the same edition.
  return JSON.stringify([item.type, "unidentified", index]);
}

export function inferAssetLabel(item: ReportIndexItem): string {
  if (item.type === "market_risk_weekly") return "MARKET";
  if (item.type === "options_report" || item.type === "options_analysis") return "OG";
  if (item.type === "jin10_oil_report") return "OIL";
  if (item.type === "jin10_fx_report") return "FX";
  if (item.type === "jin10_market_observation_report") return "市场观察";
  return "XAUUSD";
}

export function reportMatchesAsset(item: ReportIndexItem, asset: string | null): boolean {
  if (!asset || asset === "all") return true;
  if (asset === "XAUUSD") return XAUUSD_REPORT_TYPES.has(item.type);
  if (asset === "OG") return item.type === "options_report" || item.type === "options_analysis";
  if (asset === "OIL") return OIL_REPORT_TYPES.has(item.type);
  if (asset === "FX") return FX_REPORT_TYPES.has(item.type);
  return true;
}

export type MarketObservationSubtype = "observation" | "odds";

export function detectMarketObservationSubtype(...values: Array<string | null | undefined>): MarketObservationSubtype | null {
  const text = values.filter(Boolean).join(" ");
  if (/市场赔率数据表|市场赔率表|赔率表|market odds/i.test(text)) return "odds";
  if (/VIP每日市场观察|每日市场观察|市场观察|market observation/i.test(text)) return "observation";
  return null;
}

export function marketObservationSubtypeLabel(value: MarketObservationSubtype): string {
  if (value === "odds") return "市场赔率";
  return "市场观察";
}

export function getMarketObservationSubtype(item: ReportIndexItem): MarketObservationSubtype | null {
  if (item.type !== "jin10_market_observation_report") return null;
  return detectMarketObservationSubtype(item.source_title, item.title) ?? "observation";
}

export function reportEditionStamp(item: ReportIndexItem): string {
  const clock = (value: string) => researchTime(value).replace(/:00 北京时间$/, "").replace(/ 北京时间$/, "");
  const phase = item.bulletin_phase === "FINAL" ? "终版" : item.bulletin_phase === "PRELIMINARY" ? "初版" : null;
  const cutoff = item.analysis_cutoff?.trim() || null;
  const generated = item.generated_at?.trim() || null;
  return [
    phase,
    cutoff && `截止 ${clock(cutoff)}`,
    generated && `生成 ${clock(generated)}`,
  ].filter(Boolean).join(" · ") || "版次时点待核";
}

export function getReportTitle(item: ReportIndexItem): string {
  if (item.title) return localizeRegistryTitle(item.title);
  const dateLabel = item.trade_date || "-";
  if (item.type === "gold_policy_daily") return `黄金现货（XAUUSD）黄金日结报告 · ${dateLabel}`;
  if (item.type === "final_report") return `黄金现货（XAUUSD）综合报告 · ${dateLabel}`;
  if (item.type === "macro_report") return `黄金现货（XAUUSD）宏观流动性报告 · ${dateLabel}`;
  if (item.type === "gold_macro_daily") return `黄金宏观日报 · ${dateLabel}`;
  if (item.type === "weekly_context_revision") return `黄金现货（XAUUSD）周报最新上下文修正 · ${dateLabel}`;
  if (item.type === "options_report") return `黄金期权结构报告 · ${dateLabel}`;
  if (item.type === "jin10_weekly_report") return `黄金周报 · ${dateLabel}`;
  if (item.type === "jin10_daily_report") return `黄金日报 · ${dateLabel}`;
  if (item.type === "jin10_positioning_report") return `持仓报告 · ${dateLabel}`;
  if (item.type === "jin10_technical_levels_report") return `点位报告 · ${dateLabel}`;
  if (item.type === "jin10_oil_report") return `原油报告 · ${dateLabel}`;
  if (item.type === "jin10_fx_report") return `外汇报告 · ${dateLabel}`;
  if (item.type === "jin10_market_observation_report") return `市场观察 · ${dateLabel}`;
  if (item.type === "observation_report") return `研究观察报告 · ${dateLabel}`;
  if (item.type === "observation_strategy_card") return `观察策略卡 · ${dateLabel}`;
  return `${reportTypeLabel(item.type)} · ${dateLabel}`;
}

export function localizeRegistryTitle(title: string): string {
  return title.replace(/^XAUUSD Gold Policy Daily Report（(\d{4}-\d{2}-\d{2})）$/, "黄金日结报告（$1）");
}

/**
 * Build the human-readable search surface used by both the report rail and
 * the main list.  Search must follow what a reader sees (for example
 * "黄金"), while retaining the raw type as a compatibility term for links
 * and existing bookmarks.
 */
export function reportSearchText(item: ReportIndexItem): string {
  return [
    reportTypeLabel(item.type),
    reportAssetLabel(inferAssetLabel(item)),
    getReportTitle(item),
    item.title ?? "",
    item.source_title ?? "",
    item.report_id,
    item.run_id,
    item.snapshot_id,
    item.trade_date,
    item.type,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
}

export function matchesReportSearch(item: ReportIndexItem, searchQuery: string): boolean {
  const q = searchQuery.trim().toLowerCase();
  return !q || reportSearchText(item).includes(q);
}
