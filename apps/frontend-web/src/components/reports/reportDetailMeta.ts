import type { FAStatusTone } from "@/components/shared/FAStatusPill";
import { getStatusLabel } from "@/components/shared/statusMeta";
import { getDataStatusTone } from "@/lib/status";
import type { ReportDetailView, ReportIndexItem } from "@/types/reports";
import { getReportListStatus, localizeRegistryTitle } from "./reportListMeta";

export function shortId(value: string | undefined): string {
  if (!value) return "-";
  return value.length <= 16 ? value : `${value.slice(0, 8)}...${value.slice(-4)}`;
}

export function reportFamilyLabel(value: string | undefined): string {
  if (!value) return "-";
  if (value === "gold_macro_daily_markdown") return "黄金宏观日报";
  if (value === "final_report_markdown" || value === "final_report") return "综合报告";
  if (value === "macro_report") return "宏观流动性报告";
  if (value === "cme_options_research_markdown") return "黄金期权研究";
  if (value === "cme") return "期权数据报告";
  if (value === "strategy_card" || value === "strategy_card_markdown") return "策略卡归档";
  if (value === "market_commentary_markdown") return "市场评论";
  if (value === "gold_session_research_markdown") return "日内综合研判";
  if (value === "gold_close_review_markdown") return "黄金收盘复盘";
  if (value === "gold_macro_weekly_markdown") return "黄金宏观周报";
  if (value === "market_risk_weekly_markdown") return "市场风险周报";
  if (value === "observation_strategy_card") return "观察策略归档";
  if (value === "observation_report_markdown") return "研究诊断归档";
  if (value === "observation_daily_report") return "综合研究报告";
  if (value === "gold_policy_daily_report") return "黄金日结报告";
  if (value === "macro_event_followup_supplement") return "宏观事件补充分析";
  if (value === "weekly_context_revision_supplement") return "周报上下文修订";
  if (value === "jin10_weekly_visual") return "周报";
  if (value === "jin10_daily_visual") return "日报";
  if (value === "jin10_market_observation_report") return "市场观察";
  return /_/.test(value) ? "研究报告" : value;
}

export function reportTitleLabel(value: string | undefined): string {
  if (!value) return "-";
  const normalized = value.trim().toLowerCase();
  if (normalized.includes("宏观事件跟进补充")) return "宏观事件补充分析";
  if (normalized === "jin10 daily report") return "日报";
  if (normalized === "jin10 weekly report") return "周报";
  if (normalized === "daily report") return "日报";
  if (normalized === "weekly report") return "周报";
  return localizeRegistryTitle(value);
}

export function statusTone(status: ReportDetailView["data_status"]): FAStatusTone {
  const tone = getDataStatusTone(status);
  if (tone === "success") return "up";
  if (tone === "warning") return "warn";
  if (tone === "danger") return "down";
  if (tone === "info") return "info";
  return "dim";
}

export function reportLifecycleLabel(status: string | null | undefined): string {
  if (status?.trim().toLowerCase() === "needs_review") return "待质量复核";
  return getStatusLabel(status, "report");
}

export function reviewStatusLabel(status: string | null | undefined): string {
  const value = (status || "").toLowerCase();
  if (value === "not_required") return "未要求人工审查";
  return getStatusLabel(status, "review");
}

function detailQualification(data: Pick<ReportDetailView, "meta" | "research_identity">, available: boolean) {
  const { meta } = data;
  const identity = meta.report_identity;
  // Observation details have a pending workflow and a blocked registry decision.
  // Only the registry's review field describes publication qualification here.
  const pendingObservation = meta.review_status === "pending" && identity?.review_status === "blocked"
    && identity.authority === "observation_only" && identity.output_mode === "observe"
    && meta.publish_allowed === false && identity.publish_allowed === false;
  return getReportListStatus({
    ...meta, available, research_identity: data.research_identity,
    review_status: pendingObservation ? undefined : meta.review_status,
  });
}

export function reportNeedsReadingWarning(data: Pick<ReportDetailView, "meta" | "data_status" | "research_identity">): boolean {
  return data.data_status !== "available" || detailQualification(data, true).referenceOnly;
}

export function getReportDetailStatus(data: Pick<ReportDetailView, "meta" | "available_tabs" | "research_identity">) {
  return detailQualification(data, data.available_tabs.length > 0);
}

export function reportSelectionDifference(item: ReportIndexItem | null | undefined, data: ReportDetailView): string | null {
  if (!item) return null;
  const mismatch = (["report_id", "run_id", "snapshot_id", "trade_date"] as const).some(key =>
    item[key] && data.meta[key] && item[key] !== data.meta[key]);
  const versionMismatch = item.research_identity?.research_version && data.research_identity?.research_version
    && item.research_identity.research_version !== data.research_identity.research_version;
  if (mismatch || versionMismatch) return "列表摘要与详情的身份或版本不一致；以下仅展示详情自身正文和资格，未合并列表字段。";
  const list = getReportListStatus(item), detail = getReportDetailStatus(data);
  return list.description !== detail.description ? "列表摘要与详情的资格信息不同；以下仅按详情自身字段展示，列表资格未回填。" : null;
}

export function biasLabel(value: string | null | undefined): string {
  const normalized = (value || "").toLowerCase();
  if (normalized === "bullish") return "偏多";
  if (normalized === "bearish") return "偏空";
  if (normalized === "mixed") return "混合";
  if (normalized === "neutral") return "中性";
  return value || "-";
}
