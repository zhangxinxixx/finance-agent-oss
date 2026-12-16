import { readerValue } from "@/lib/readerLabels";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { readableWarning } from "@/lib/researchReading";
import { useMemo, useState, type ReactNode } from "react";
import { CheckCircle2, FileText, FolderTree, Loader2, SearchCheck, ShieldAlert, XCircle } from "lucide-react";
import { Link } from "react-router-dom";
import { ApiError } from "@/adapters/apiClient";
import { excludeEventFlowReportInput, includeEventFlowReportInput } from "@/adapters/eventFlow";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FASourceTraceBadge } from "@/components/shared/FASourceTraceBadge";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { formatDateTime } from "@/lib/date";
import { compactSourceLabel, dedupeSourceRefs, normalizeSourceRefs } from "@/lib/sourceRefs";
import type { SourceRef } from "@/types/common";
import type { EventFlowActionResponse, EventFlowBriefSummary, EventFlowReportInputItem, Jin10ArticleBriefBundle } from "@/types/event-flow";
import { EventFlowSourceRefsCard } from "./EventFlowSourceRefsCard";
import {
  formatEventFlowHeadline,
  formatEventFlowHeadlineSummary,
  formatEventFlowTagLabel,
  formatEventFlowArtifactLabel,
  translateEventFlowFieldLabel,
  translateEventFlowGroupLabel,
  translateEventFlowValue,
} from "./eventFlowFormat";

function inputListSection({
  title,
  icon,
  items,
  emptyText,
}: {
  title: string;
  icon: typeof FileText;
  items: string[];
  emptyText: string;
}) {
  const Icon = icon;
  return (
    <section className="space-y-2">
      <div className="flex items-center gap-1.5 text-[10px] font-semibold text-[var(--fg-5)]">
        <Icon size={11} />
        <span>{title}</span>
      </div>
      {items.length === 0 ? (
        <div className="mt-2 text-[11px] leading-5 text-[var(--fg-4)]">{emptyText}</div>
      ) : (
        <ul className="mt-2 space-y-1.5">
          {items.map((item) => (
            <li key={`${title}-${item}`} className="flex gap-2 text-[11px] leading-5 text-[var(--fg-2)]">
              <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-[var(--fg-5)]" />
              <span>{readerValue(item, "中文研究条目尚未提供，参考条件待确认。")}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function briefArtifactRows(bundle: Jin10ArticleBriefBundle | null | undefined): Array<{ label: string; value: string }> {
  if (!bundle) return [];
  return [
    { label: "日期", value: bundle.date },
    { label: "截至", value: bundle.as_of ? formatDateTime(bundle.as_of) : "—" },
    { label: "摘要数", value: String(bundle.brief_count) },
  ];
}

function collectBriefRefs(bundle: Jin10ArticleBriefBundle | null | undefined): SourceRef[] {
  return dedupeSourceRefs(bundle?.briefs.flatMap((brief) => normalizeSourceRefs(brief.source_refs)) ?? []);
}

function feishuMonitorPath(date: string | null | undefined): string | null {
  return date ? `/feishu-monitor?date=${encodeURIComponent(date)}` : null;
}

function ArticleBriefSummary({ bundle }: { bundle: Jin10ArticleBriefBundle | null | undefined }) {
  if (!bundle || bundle.briefs.length === 0) {
    return (
      <FACard title="文章摘要输入" eyebrow="文章摘要" accent="warn">
        <FAEmptyState title="暂无文章摘要" description="当前没有可展示的文章摘要输入。" className="py-6" />
      </FACard>
    );
  }

  return (
    <FACard
      title="文章摘要输入"
      eyebrow="文章摘要"
      accent="warn"
      action={<FAStatusPill tone="info">{bundle.brief_count} 条</FAStatusPill>}
      bodyClassName="space-y-3"
    >
      <div className="flex flex-wrap items-center gap-2 text-[10px] text-[var(--fg-4)]">
        {bundle.as_of ? <FASourceTraceBadge source={formatDateTime(bundle.as_of)} status="updated_at" tone="info" /> : null}
        <span>日期：{bundle.date}</span>
        {feishuMonitorPath(bundle.date) ? (
          <Link
            to={feishuMonitorPath(bundle.date)!}
            className="inline-flex h-6 items-center rounded-[var(--radius-pill)] border border-[var(--border)] px-2 text-[9px] font-semibold text-[var(--fg-4)] transition-colors hover:border-[var(--brand-gold)] hover:text-[var(--brand)]"
          >
            飞书监控
          </Link>
        ) : null}
      </div>

      <div className="grid gap-2 text-[10px] text-[var(--fg-4)] sm:grid-cols-2 xl:grid-cols-3">
        {briefArtifactRows(bundle).map((row) => (
          <div key={row.label} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-panel)] px-2.5 py-2">
            <div className="text-[var(--fg-5)]">{translateEventFlowFieldLabel(row.label)}</div>
            <div className="mt-1 break-all font-mono text-[11px] text-[var(--fg-2)]">{row.value}</div>
          </div>
        ))}
      </div>

      <div className="grid gap-3 xl:grid-cols-2">
        {bundle.briefs.slice(0, 4).map((brief) => (
          <article key={brief.brief_id} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <FAStatusPill tone="warn">{translateEventFlowValue(brief.display_bucket)}</FAStatusPill>
              <FAStatusPill tone={brief.access_status === "readable" ? "up" : "warn"}>{translateEventFlowValue(brief.access_status)}</FAStatusPill>
            </div>
            {(() => {
              const headline = formatEventFlowHeadlineSummary(brief.headline, 72);
              return (
                <div className="mt-2 space-y-0.5">
                  <div className="min-w-0 text-[12px] font-semibold leading-5 text-[var(--fg-1)]">
                    {headline.foreign ? (headline.raw || headline.lead) : headline.lead}
                  </div>
                  {headline.subline && !headline.foreign ? <div className="text-[11px] leading-5 text-[var(--fg-4)]">{headline.subline}</div> : null}
                  {headline.foreign ? (
                    <span className="inline-flex h-5 items-center rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-2 text-[9px] font-semibold text-[var(--fg-5)]">
                      原文 · 中文标题待补
                    </span>
                  ) : null}
                </div>
              );
            })()}
            {brief.analysis_summary ? <div className="mt-2 text-[11px] leading-5 text-[var(--fg-2)]">{readerValue(brief.analysis_summary, "本条摘要的中文影响分析尚未提供。")}</div> : null}
            {brief.key_points.length > 0 ? (
              <ul className="mt-2 space-y-1 text-[11px] leading-5 text-[var(--fg-3)]">
                {brief.key_points.slice(0, 3).map((point) => (
                  <li key={`${brief.brief_id}-${point}`} className="flex gap-2">
                    <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-[var(--fg-5)]" />
                    <span>{readerValue(point, "中文要点尚未提供，相关影响待核实。")}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {brief.original_excerpt ? (
              <div className="mt-2">
                <ResearchDetails label="查看原文全文摘录">
                  <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-panel)] p-2.5 text-[11px] leading-5 text-[var(--fg-3)]">
                    {brief.original_excerpt}
                  </div>
                </ResearchDetails>
              </div>
            ) : null}
            <div className="mt-2 flex flex-wrap gap-1.5">
              {[...brief.asset_tags, ...brief.topic_tags].map(formatEventFlowTagLabel).slice(0, 8).map((tag) => (
                <span
                  key={`${brief.brief_id}-${tag}`}
                  className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-panel)] px-2 py-0.5 text-[9px] font-semibold text-[var(--fg-5)]"
                >
                  {tag}
                </span>
              ))}
            </div>
          </article>
        ))}
      </div>
    </FACard>
  );
}

export function EventFlowReportInputsPanel({
  briefSummary,
  articleBriefs,
  reportInputItems = [],
  sourceRefs,
}: {
  briefSummary?: EventFlowBriefSummary | null;
  articleBriefs?: Jin10ArticleBriefBundle | null;
  reportInputItems?: EventFlowReportInputItem[];
  sourceRefs?: SourceRef[];
}) {
  const pageRefs = dedupeSourceRefs(sourceRefs ?? []);
  const briefRefs = collectBriefRefs(articleBriefs);
  const groupedInputs = useMemo(() => {
    const groups = new Map<string, EventFlowReportInputItem[]>();
    for (const item of reportInputItems) {
      const bucket = groups.get(item.group) ?? [];
      bucket.push(item);
      groups.set(item.group, bucket);
    }
    return Array.from(groups.entries());
  }, [reportInputItems]);

  const singleSourceCount = reportInputItems.filter((item) => (item.verification_status ?? "").includes("single_source") || (item.verification_status ?? "").includes("unverified") || (item.verification_status ?? "").includes("verification")).length;
  const readableInputCount = reportInputItems.filter((item) => item.access_status === "readable").length;

  return (
    <div className="space-y-4">
      <FACard
        title="研究输入"
        accent="brand"
        bodyClassName="space-y-3"
      >
        <div className="grid gap-2 text-[10px] text-[var(--fg-4)] sm:grid-cols-2 xl:grid-cols-4">
          {[
            { label: "可操作输入项", value: `${reportInputItems.length} 项`, hint: "支持人工纳入或排除登记" },
            { label: "单源／待验证", value: `${singleSourceCount} 项`, hint: "单一来源或待二次核验输入" },
            { label: "可读状态", value: `${readableInputCount}/${reportInputItems.length} 可读`, hint: "其余为受限或待确认访问状态" },
            { label: "来源引用", value: `${dedupeSourceRefs([...pageRefs, ...briefRefs]).length} 条`, hint: "按引用去重，同一发布方可有多条" },
          ].map((stat) => (
            <div key={stat.label} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-panel)] px-2.5 py-2">
              <div className="text-[var(--fg-5)]">{stat.label}</div>
              <div className="mt-1 font-mono text-[12px] font-semibold text-[var(--fg-1)]">{stat.value}</div>
              <div className="mt-0.5 text-[10px] text-[var(--fg-4)]">{stat.hint}</div>
            </div>
          ))}
        </div>

        {groupedInputs.length === 0 ? (
          <FAEmptyState
            title="暂无可登记输入"
            description="本批没有可登记的研究材料。"
            className="py-6"
          />
        ) : (
          groupedInputs.map(([group, items]) => (
            <section
              key={group}
              className="space-y-2 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-panel)] px-3 py-2"
            >
              <div className="flex items-center justify-between gap-3">
                <div className="text-[10px] font-semibold text-[var(--fg-5)]">{translateEventFlowGroupLabel(group)}</div>
                <FAStatusPill tone="info" dot={false}>{items.length} 项</FAStatusPill>
              </div>
              <div className="grid items-start gap-2 xl:grid-cols-2">
                {items.map((item) => (
                  <ReportInputActionCard key={item.input_id} item={item} />
                ))}
              </div>
            </section>
          ))
        )}
      </FACard>

      {reportInputItems.length === 0 && (
        <FACard
          title="报告输入摘要"
          eyebrow="输入分类与风险提示"
          accent="warn"
          bodyClassName="space-y-3"
        >
          {!briefSummary ? (
            <FAEmptyState
              title="暂无报告输入"
              description="当前摘要尚未返回新闻要点、观察清单和风险提示。"
              className="py-6"
            />
          ) : (
            <>
              <div className="grid gap-3 xl:grid-cols-3">
                {inputListSection({
                  title: "新闻要点",
                  icon: FileText,
                  items: briefSummary.newsHighlights,
                  emptyText: "未返回新闻重点。",
                })}
                {inputListSection({
                  title: "观察清单",
                  icon: SearchCheck,
                  items: briefSummary.watchlist,
                  emptyText: "未返回观察清单。",
                })}
                {inputListSection({
                  title: "风险提示",
                  icon: ShieldAlert,
                  items: briefSummary.riskPoints,
                  emptyText: "未返回风险提示。",
                })}
              </div>

              <div className="grid gap-2 text-[10px] text-[var(--fg-4)] sm:grid-cols-2 xl:grid-cols-4">
                {[
                  { label: "标题", value: formatEventFlowHeadline(briefSummary.headline || "—", 48).text },
                  { label: "状态", value: translateEventFlowValue(briefSummary.status) },
                  { label: "定价", value: translateEventFlowValue(briefSummary.pricingStatus) },
                  { label: "验证", value: translateEventFlowValue(briefSummary.verificationStatus) },
                  { label: "风险", value: translateEventFlowValue(briefSummary.riskLevel) },
                  { label: "已确认", value: String(briefSummary.counts.confirmedEventCount) },
                  { label: "摘要数", value: String(articleBriefs?.brief_count ?? 0) },
                ].map((row) => (
                  <div key={row.label} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-panel)] px-2.5 py-2">
                    <div className="text-[var(--fg-5)]">{translateEventFlowFieldLabel(row.label)}</div>
                    <div className="mt-1 break-all text-[11px] text-[var(--fg-2)]">{row.value}</div>
                  </div>
                ))}
              </div>
            </>
          )}
        </FACard>
      )}

      {articleBriefs && articleBriefs.briefs.length > 0 ? <ArticleBriefSummary bundle={articleBriefs} /> : null}

      <FACard
        title={
          <div className="flex items-center gap-2">
            <FolderTree size={12} className="text-[var(--brand-hover)]" />
            <span>来源与工件摘要</span>
          </div>
        }
        eyebrow="工件"
        accent="info"
        bodyClassName="space-y-3"
      >
        {pageRefs.length === 0 && briefRefs.length === 0 && !briefSummary?.artifactPath && !articleBriefs?.artifact_path ? (
          <FAEmptyState
            title="暂无来源与工件"
            description="当前页面没有返回可展示的来源引用或工件摘要。"
            className="py-6"
          />
        ) : (
          <>
            <div className="flex flex-wrap gap-2">
              {briefSummary?.artifactPath ? <FASourceTraceBadge source={formatEventFlowArtifactLabel(briefSummary.artifactPath)} status="artifact" tone="dim" /> : null}
              {articleBriefs?.artifact_path ? <FASourceTraceBadge source={formatEventFlowArtifactLabel(articleBriefs.artifact_path)} status="artifact" tone="dim" /> : null}
              {pageRefs.slice(0, 4).map((ref) => (
                <FASourceTraceBadge
                  key={[ref.source_ref, ref.endpoint ?? "", ref.artifact_path ?? ""].join("|")}
                  source={compactSourceLabel(ref)}
                  status={ref.status ?? "unknown"}
                />
              ))}
            </div>
            <ResearchDetails label="查看全部来源引用与工件记录">
              <EventFlowSourceRefsCard eventRefs={[]} briefRefs={briefRefs} pageRefs={pageRefs} embedded />
            </ResearchDetails>
          </>
        )}
      </FACard>
    </div>
  );
}

function actionErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.responseBody ?? error.message;
  if (error instanceof Error) return error.message;
  return "动作提交失败";
}

function actionLabel(action: string): string {
  if (action === "include") return "已登记纳入请求";
  if (action === "exclude") return "已登记排除请求";
  return "已登记请求";
}

function InputActionButton({
  label,
  icon,
  pending,
  onClick,
}: {
  label: string;
  icon: ReactNode;
  pending?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={pending}
      onClick={onClick}
      className="inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--border)] bg-[var(--bg-card-inner)] px-2.5 text-[9px] font-semibold text-[var(--fg-4)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--fg-2)] disabled:cursor-not-allowed disabled:opacity-60"
    >
      <span className="text-[var(--fg-5)]">{pending ? <Loader2 size={11} className="animate-spin" /> : icon}</span>
      <span>{label}</span>
    </button>
  );
}

function ReportInputActionCard({ item }: { item: EventFlowReportInputItem }) {
  const [pendingAction, setPendingAction] = useState<"include" | "exclude" | null>(null);
  const [receipt, setReceipt] = useState<EventFlowActionResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(action: "include" | "exclude") {
    setPendingAction(action);
    setError(null);
    try {
      const response = action === "include"
        ? await includeEventFlowReportInput(item.input_id, { reason: `report input ${item.input_id} requested include` })
        : await excludeEventFlowReportInput(item.input_id, { reason: `report input ${item.input_id} requested exclude` });
      setReceipt(response);
    } catch (cause) {
      setError(actionErrorMessage(cause));
    } finally {
      setPendingAction(null);
    }
  }

  return (
    <article className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <FAStatusPill tone="info">{translateEventFlowValue(item.input_kind)}</FAStatusPill>
            {item.verification_status ? <FAStatusPill tone="warn">{translateEventFlowValue(item.verification_status)}</FAStatusPill> : null}
            {item.access_status ? <FAStatusPill tone={item.access_status === "readable" ? "up" : "warn"}>{translateEventFlowValue(item.access_status)}</FAStatusPill> : null}
            {item.task_status ? <FAStatusPill tone="neutral">{translateEventFlowValue(item.task_status)}</FAStatusPill> : null}
          </div>
          {(() => {
            const title = formatEventFlowHeadlineSummary(item.title, 76);
            return (
              <div className="mt-2 space-y-0.5">
                <div className="min-w-0 text-[12px] font-semibold leading-5 text-[var(--fg-1)]" >
                  {title.foreign ? (title.raw || title.lead) : title.lead}
                </div>
                {title.subline && !title.foreign ? <div className="text-[11px] leading-5 text-[var(--fg-4)]">{title.subline}</div> : null}
                {title.foreign ? <span className="inline-flex h-5 items-center rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-2 text-[9px] font-semibold text-[var(--fg-5)]">原文</span> : null}
              </div>
            );
          })()}
          {item.summary && item.summary !== item.title ? <div className="mt-1 text-[11px] leading-5 text-[var(--fg-3)]">{readableWarning(item.summary)}</div> : null}
          {(item.source_url || item.access_status || item.task_status) ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px] leading-4 text-[var(--fg-4)]">
              {item.source_url ? (
                <span className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-2 py-0.5">
                  来源已挂接
                </span>
              ) : null}
              {item.access_status ? <span>访问：{translateEventFlowValue(item.access_status)}</span> : null}
              {item.task_status ? <span>任务：{translateEventFlowValue(item.task_status)}</span> : null}
              <Link
                to="/feishu-monitor"
                className="inline-flex items-center rounded-[var(--radius-pill)] border border-[var(--border)] px-2 py-0.5 font-semibold text-[var(--fg-4)] transition-colors hover:border-[var(--brand-gold)] hover:text-[var(--brand)]"
              >
                飞书监控
              </Link>
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-1.5">
          <InputActionButton
            label="纳入"
            icon={<CheckCircle2 size={11} />}
            pending={pendingAction === "include"}
            onClick={() => void submit("include")}
          />
          <InputActionButton
            label="排除"
            icon={<XCircle size={11} />}
            pending={pendingAction === "exclude"}
            onClick={() => void submit("exclude")}
          />
        </div>
      </div>

      <ResearchDetails label={item.original_title ? "查看原文与登记依据" : "查看登记依据"}>
        {item.original_title && <p className="fa-body-text break-words">{item.original_title}</p>}
        <p className="break-all">输入编号　{item.input_id}</p>
        {item.artifact_path && <p>{formatEventFlowArtifactLabel(item.artifact_path)}</p>}
        <EvidenceRecordActions record={item} label="研究输入" url={item.source_url} />
      </ResearchDetails>

      {receipt ? (
        <div className="mt-3 rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-[11px] leading-5 text-[var(--fg-2)]">
          <div className="flex flex-wrap items-center gap-1.5">
            <FAStatusPill tone="warn">{actionLabel(receipt.action)}</FAStatusPill>
            <FAStatusPill tone="info">{translateEventFlowValue(receipt.status)}</FAStatusPill>
            {receipt.review_id ? <FAStatusPill tone="warn">待复核</FAStatusPill> : null}
          </div>
          <EvidenceRecordActions record={receipt} label="研究材料处理记录" />
        </div>
      ) : null}

      {error ? (
        <div className="mt-3 rounded-[var(--radius-sm)] border border-[var(--down-border)] bg-[var(--down-soft)] px-3 py-2 text-[11px] leading-5 text-[var(--down)]">
          {readerValue(error, "研究材料处理失败，请稍后重试。") }
        </div>
      ) : null}
    </article>
  );
}
