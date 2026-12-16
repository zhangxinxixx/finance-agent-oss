import { ResearchIdentity } from "@/components/shared/ResearchIdentity";
import { ResearchTradePlanCard } from "@/components/shared/ResearchTradePlanCard";
import { readableWarning, uniqueReading } from "@/lib/researchReading";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useLocation, useParams } from "react-router-dom";
import {
  ReportGoldMacroOverviewCard,
  ReportDetailHero,
  ReportGenerationTraceCard,
  ReportMarketObservationCard,
} from "@/components/reports/ReportDetailSections";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAWarningBanner } from "@/components/shared/FAWarningBanner";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ReportMarketOddsMatrix } from "@/components/reports/ReportMarketOddsMatrix";
import { cmeReaderBrief, ReportArtifactPanel } from "@/components/reports/ReportArtifactPanel";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { ResultIdentityBar } from "@/components/shared/ResultIdentityBar";
import { getReportDetailStatus, reportFamilyLabel, reportSelectionDifference } from "@/components/reports/reportDetailMeta";
import { cmeBulletinLabel, isObservationReport, isPeriodReview, reportAssetLabel } from "@/components/reports/reportListMeta";
import { useReportDetail, useReportEvidence } from "@/hooks/useReportDetail";
import type { ReportArtifactTabKey, ReportDetailView } from "@/types/reports";
import { reportsReturnTarget } from "@/components/reports/reportsNavigation";
import { auditStatusLabel, auditStatusTone, callerLabel, modelDisplayLabel } from "@/components/llm-audit/llmAuditFormat";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import { compareGoldReportResearch, readGoldReadingContext } from "@/components/gold-workspace/goldReadingNavigation";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import { ReaderToc, ReportReader } from "@/components/research/ReportReader";
import { StateNotice } from "@/components/ui/primitives";
import { getDataStatusLabel } from "@/lib/status";

function reportTabLabel(tab: ReportArtifactTabKey, fallback?: string | null): string {
  if (fallback) return fallback;
  if (tab === "analysis") return "分析稿";
  if (tab === "source") return "来源稿";
  if (tab === "visual") return "可视稿";
  if (tab === "evidence") return "证据包";
  return "报告内容";
}

function DeferredEvidence({ reportId, artifactIds, active }: { reportId: string; artifactIds: string[]; active: boolean }) {
  const evidence = useReportEvidence(reportId, artifactIds, active);
  if (!active) return null;
  if (evidence.isPending) return <StateNotice kind="loading" title="正在读取本版证据包…" />;
  if (evidence.error) {
    return <StateNotice kind="error" title="本版证据包读取失败"
      message={readingErrorMessage(evidence.error, "证据包暂不可用，可切换回正文继续阅读。")}
      onRetry={() => void evidence.refetch()} />;
  }
  return <ReportArtifactPanel tab={evidence.data} />;
}

function currentMarketContextLines(value: Record<string, unknown>): string[] {
  return ["independent_context", "summary", "quality_status", "status", "as_of", "generated_at"]
    .map((key) => value[key])
    .filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

function authorityText(data: ReportDetailView): string {
  const value = data.meta.report_identity?.authority ?? data.meta.authority;
  if (value === "observation_only") return "观察";
  if (value === "historical_only") return "历史参考";
  if (value === "research_candidate") return "研究候选";
  if (data.meta.output_mode === "research" && data.meta.publish_allowed === false) return "仅供研究";
  return value?.trim() || "未记录";
}

function ReaderNotices({ items }: { items: Array<{ key: string; title: string; description: string; tone: "down" | "warn" }> }) {
  if (items.length === 0) return null;
  const [first, ...rest] = items;
  return (
    <aside className={`v338-reader-notice v338-reader-notice-${first.tone}`} aria-label="阅读提示">
      <p><strong>{first.title}</strong>{first.description ? ` ${first.description}` : ""}</p>
      {rest.length > 0 ? (
        <details className="v338-reader-notice-more">
          <summary>另有 {rest.length} 条提示</summary>
          {rest.map((item) => (
            <p key={item.key}><strong>{item.title}</strong>{item.description ? ` ${item.description}` : ""}</p>
          ))}
        </details>
      ) : null}
    </aside>
  );
}

export function ReportDetailPage() {
  const [originalId, setOriginalId] = useState<string | null>(null);
  const { reportId } = useParams<{ reportId: string }>();
  const location = useLocation();
  const goldReading = readGoldReadingContext(location.state?.goldWorkspaceResult);
  const returnTo = reportsReturnTarget(location.state);
  const backToList = reportId && location.state?.reportsReturnTo === returnTo
    ? `${returnTo}#report-${encodeURIComponent(reportId)}` : returnTo;
  const { data, isLoading, isRefreshing, loadingAttachments, error, refetch } = useReportDetail(reportId);
  const [selection, setSelection] = useState<{ reportId: string | undefined; tab: ReportArtifactTabKey }>({
    reportId, tab: location.state?.reportTab === "evidence" ? "evidence" : "analysis",
  });
  const tabs = useMemo<ReportArtifactTabKey[]>(
    () => data?.deferred_evidence_ids ? [...data.available_tabs, "evidence"] : data?.available_tabs ?? [],
    [data?.available_tabs, data?.deferred_evidence_ids],
  );
  const preferredTab = tabs.includes("analysis") ? "analysis" : tabs[0] ?? "analysis";
  const activeTab = selection.reportId === reportId && tabs.includes(selection.tab) ? selection.tab : preferredTab;
  const setActiveTab = (tab: ReportArtifactTabKey) => setSelection({ reportId, tab });

  useEffect(() => {
    if (tabs.length === 0 || loadingAttachments) return;
    if (selection.reportId !== reportId || !tabs.includes(selection.tab)) {
      setSelection({ reportId, tab: preferredTab });
    }
  }, [reportId, preferredTab, selection, tabs, loadingAttachments]);

  if (isLoading && !data) {
    return (
      <ReportReader>
        <StateNotice kind="loading" title="正在加载报告详情…" message="正在校验报告身份与证据包内容" />
      </ReportReader>
    );
  }

  if (data?.meta.superseded_by_report_id) {
    return <Navigate replace to={`/reports/${encodeURIComponent(data.meta.superseded_by_report_id)}`} state={location.state} />;
  }
  if (!data) {
    return (
      <ReportReader>
        <section className="v338-reader-sheet" aria-labelledby="report-detail-error-title">
          <h1 id="report-detail-error-title" className="v338-reader-title">报告详情加载失败</h1>
          <FAWarningBanner
            title="标准详情页当前不可用"
            description={readingErrorMessage(error, "报告详情加载失败，请稍后重试。")}
            tone="down"
            action={
              <div className="v338-reader-actions">
                <button type="button" onClick={refetch} className="v338-reader-tool">重试</button>
                <Link to={backToList} className="v338-text-link">← 返回报告中心</Link>
                {goldReading ? <Link to="/dashboard" state={{ goldWorkspaceResult: goldReading }} className="v338-text-link">← 返回市场总览</Link> : null}
              </div>
            }
          />
        </section>
      </ReportReader>
    );
  }

  const tab = data.tabs[activeTab] ?? null;
  const canCompare = Boolean(tab?.originalContent) && activeTab === "analysis"
    && (data.meta.family === "final_report_markdown" || data.meta.family === "macro_report"
      || data.meta.family === "gold_macro_daily_markdown");
  const showOriginal = canCompare && originalId === data.report_id;
  const currentTab = showOriginal && tab?.originalContent ? { ...tab, content: tab.originalContent } : tab;
  const qualityBlocked = data.data_status === "unavailable" && data.meta.lifecycle_status === "needs_review";
  const hasMarketObservation = data.market_odds_evidence || data.meta.family === "jin10_market_observation_report" || data.structured_payload?.report_type === "market_observation";
  const tabOptions = tabs.map((tab) => ({
    value: tab,
    label: reportTabLabel(tab, data.tabs[tab]?.label),
  }));
  const metrics = [
    { label: "资产", value: reportAssetLabel(data.meta.asset) },
    { label: "日期", value: data.meta.trade_date ?? "-" },
  ];
  const qualification = getReportDetailStatus(data);
  const selectionDifference = reportSelectionDifference(location.state?.reportSelection, data);
  const qualificationPending = isRefreshing || Boolean(error);
  const isMacroDaily = data.meta.family === "gold_macro_daily_markdown";
  const isResearchEdition = isMacroDaily || ["final_report_markdown", "observation_report_markdown"].includes(data.meta.family ?? "");
  const isSessionResearch = data.meta.family === "gold_session_research_markdown";
  const period = isPeriodReview(data.meta.family);
  const generation = period ? data.structured_payload?.generation : null;
  const marketClose = generation && typeof generation === "object" && "market_close" in generation
    ? generation.market_close : null;
  const isMarketRisk = data.meta.family === "market_risk_weekly_markdown";
  const isFrozenResearch = isSessionResearch || period || isMarketRisk;
  const sessionSources = isFrozenResearch && data.structured_payload?.source_refs;
  const relatedReports = Array.isArray(sessionSources) ? sessionSources.flatMap(source => {
    if (typeof source?.ref !== "string") return [];
    if (source.source_key === "macro" && source.ref.startsWith("gold_macro_daily:"))
      return [{ id: source.ref, label: "本期宏观早报" }];
    if (source.source_key === "previous" && source.ref.startsWith("gold_session_research:"))
      return [{ id: source.ref, label: "上一版综合研判" }];
    return [];
  }) : [];
  const weeklyId = isMacroDaily && data.meta.input_snapshot_ids.find(id => id.startsWith("gold_macro_weekly:"));
  if (weeklyId) relatedReports.push({ id: weeklyId, label: "本周研判依据 · 黄金宏观周报" });
  const isCmeEdition = data.meta.family === "cme_options_research_markdown";
  const cmeInput = isMacroDaily && data.structured_payload?.cme_input_snapshot_id;
  const hasCmeInput = typeof cmeInput === "string" && data.meta.input_snapshot_ids.includes(cmeInput);
  const bulletin = isCmeEdition && data.structured_payload?.data_source;
  const bulletinLabel = bulletin && typeof bulletin === "object" && "status" in bulletin
    ? cmeBulletinLabel(bulletin.status) : null;
  const summaryChips = bulletinLabel ? [bulletinLabel] : [];
  const readerBrief = isCmeEdition && activeTab === "analysis" && currentTab?.format === "markdown"
    ? data.reader_brief || cmeReaderBrief(currentTab.content)
    : null;
  const hasTradePlan = data.meta.family !== "gold_policy_daily_report" || Boolean(data.final_trade_plan);
  const showTradePlan = hasTradePlan && !isFrozenResearch && !isMacroDaily && !isCmeEdition && !qualityBlocked && activeTab === "analysis" && tabs.includes("analysis") && data.report_id === reportId;
  const tocContent = !qualityBlocked && currentTab?.available && currentTab.format === "markdown" ? currentTab.content : "";
  const notices = [
    qualityBlocked ? {
      key: "quality",
      title: "报告未通过质量审核",
      description: "正文与图表缺少足够的可用证据，暂不可参考；需补齐证据并复核。",
      tone: "down" as const,
    } : null,
    data.warnings.length ? {
      key: "warnings",
      title: "需要留意的地方",
      description: uniqueReading(data.warnings.map((warning) => readableWarning(warning.message))).join("；"),
      tone: data.warnings.some((warning) => warning.severity === "error") ? "down" as const : "warn" as const,
    } : null,
    !qualityBlocked && hasMarketObservation ? {
      key: "observation",
      title: "市场观察仅作单源辅助证据",
      description: [
        readableWarning(String(data.market_odds_evidence?.interpretation.notice ?? "外部观察不独立决定策略方向。")),
        data.market_odds_evidence?.analysis_context && data.market_odds_evidence.analysis_context.quality_status !== "accepted" ? "部分分析，需复核。" : "",
      ].filter(Boolean).join("；"),
      tone: "warn" as const,
    } : null,
    isRefreshing || error ? {
      key: "refresh",
      title: isRefreshing ? "正在重新读取本报告" : "报告刷新失败，保留上次读取结果",
      description: isRefreshing
        ? "正文与证据暂沿用上次完整读取结果；更新完成后一起替换。"
        : "当前正文与证据来自上次成功读取，仅供复核；此次读取未完成，请重试。",
      tone: "warn" as const,
    } : null,
  ].filter((item): item is { key: string; title: string; description: string; tone: "down" | "warn" } => item !== null);

  return (
    <ReportReader>
      <div className="v338-reader-page">
        <ReportDetailHero
          data={data}
          metrics={metrics}
          onRefresh={refetch}
          isRefreshing={isRefreshing || loadingAttachments}
          tabs={qualityBlocked ? [] : tabOptions}
          activeTab={activeTab}
          onTabChange={setActiveTab}
          summaryChips={summaryChips}
          returnTo={backToList}
          qualificationPending={qualificationPending}
        />
        {loadingAttachments ? <p role="status" className="fa-muted-text">正在读取其余报告页签…</p> : null}
        <ReaderNotices items={notices} />
        {selectionDifference ? <ResearchDetails label="查看列表与详情差异">
          <p className="fa-muted-text">{selectionDifference}</p>
        </ResearchDetails> : null}

        <div className="v338-reader-layout">
          <aside className="v338-reader-rail" aria-label="报告档案与目录">
            {isMarketRisk && <section className="v338-reader-entry" aria-label="市场风险研究入口">
              <Link className="v338-text-link" to={"/dashboard/analysis?view=market-risk-weekly&week_report=" + encodeURIComponent(data.report_id)}>在综合研究中打开本期周报 →</Link>
            </section>}
            {goldReading ? <section aria-label="来源研究与返回" className="v338-reader-entry">
              <p>{compareGoldReportResearch(goldReading, { report_id: data.report_id, run_id: data.meta.run_id ?? null,
                snapshot_id: data.meta.snapshot_id ?? null, trade_date: data.meta.trade_date ?? null })}</p>
              <Link to="/dashboard" state={{ goldWorkspaceResult: goldReading }} className="v338-text-link">← 返回市场总览</Link>
            </section> : null}
            {!qualityBlocked && !qualificationPending && (isResearchEdition || isCmeEdition) ? <section aria-label="同版研究入口" className="v338-reader-entry">
              {isResearchEdition && <Link to={reportEditionLink("/dashboard/analysis", data.report_id)} state={{ reportsReturnTo: returnTo }} className="v338-text-link">打开本版综合研究 →</Link>}
              {(isCmeEdition || hasCmeInput) && <Link to={reportEditionLink("/cme-options", data.report_id)} state={{ reportsReturnTo: returnTo }} className="v338-text-link">查看本版 CME 证据 →</Link>}
              {isMacroDaily && !hasCmeInput && <span className="fa-muted-text">本版未核实 CME 输入</span>}
            </section> : null}
            {isSessionResearch && !qualityBlocked && !qualificationPending && (
              <section aria-label="本期日内短线" className="v338-reader-entry">
                <Link to={reportEditionLink("/strategy", data.report_id)} className="v338-text-link">查看本期短线策略与多周期图 →</Link>
              </section>
            )}
            {!qualityBlocked && !qualificationPending && relatedReports.length > 0 ? <section aria-label="本版研究来源" className="v338-reader-entry">
              {relatedReports.map(ref => <Link key={ref.id} to={"/reports/" + encodeURIComponent(ref.id)}
                state={{ reportsReturnTo: returnTo }} className="v338-text-link">{ref.label} →</Link>)}
            </section> : null}
            {!isFrozenResearch && (qualityBlocked || (!isResearchEdition && !isCmeEdition)) && !goldReading && !loadingAttachments && !qualificationPending && data.meta.asset === "XAUUSD" ? <section aria-label="冻结研究入口" className="v338-reader-entry">
              <p>可以按这份报告当时的内容阅读，不会混入更新的行情。</p>
              <Link to="/dashboard" state={{ frozenGoldReport: data, reportsReturnTo: returnTo }} className="v338-text-link">在工作台冻结阅读本报告</Link>
            </section> : null}
            {showTradePlan ? <ResearchTradePlanCard
              key={data.report_id}
              embedded
              identity={data.research_identity}
              plan={data.final_trade_plan}
              tradeDate={data.meta.trade_date}
              asOf={data.meta.asOf}
              observation={isObservationReport(data.meta)}
              referenceOnly={qualification.referenceOnly || qualificationPending}
            /> : null}
            {!readerBrief && <section className="v338-reader-archive" aria-label="报告档案">
              <h2>报告档案</h2>
              <dl className="v338-reader-kv">
                <div><dt>资产</dt><dd>{reportAssetLabel(data.meta.asset)}</dd></div>
                <div><dt>交易日</dt><dd>{data.meta.trade_date ?? "未记录"}</dd></div>
                {period && typeof marketClose === "string" ? <div><dt>现货收盘</dt><dd>{researchTime(marketClose)}</dd></div> : null}
                {period && data.meta.asOf ? <div><dt>研究截至</dt><dd>{researchTime(data.meta.asOf)}</dd></div> : null}
                <div><dt>报告类型</dt><dd>{reportFamilyLabel(data.meta.family)}</dd></div>
                <div><dt>阅读范围</dt><dd>{authorityText(data)}</dd></div>
                <div><dt>数据状态</dt><dd>{getDataStatusLabel(data.data_status)}</dd></div>
                {!data.meta.qualification && <div><dt>状态</dt><dd>{qualificationPending ? "正在重新核对" : qualification.label}</dd></div>}
              </dl>
            </section>}
            {tocContent && !readerBrief ? <ReaderToc content={tocContent} /> : null}
            {!qualityBlocked && data.gold_macro_overview ? (
              <ReportGoldMacroOverviewCard data={data} overview={data.gold_macro_overview} title="本版黄金主线" reportId={isResearchEdition ? data.report_id : undefined} />
            ) : null}
            {!qualityBlocked && hasMarketObservation ? <ReportMarketObservationCard data={data} /> : null}
            {isMarketRisk ? <details className="v338-reader-fold">
              <summary>本期数据与快照</summary>
              <p>资料截止 {researchTime(data.meta.report_identity?.analysis_cutoff)}</p>
              {data.meta.input_snapshot_ids.map(id => <p key={id} className="break-all">{id}</p>)}
            </details> : <details className="v338-reader-fold">
              <summary>是否与当前判断同一版</summary>
              <ResearchIdentity identity={data.research_identity} />
              {!isMacroDaily ? <ResultIdentityBar
                identity={data.result_identity}
                subjectLabel="报告自身"
                baselineLabel="当前有效的黄金研究基线"
              /> : null}
            </details>}
          </aside>

          <div className="v338-reader-main">
            {!qualityBlocked && !qualificationPending && data.deferred_evidence_ids &&
              <DeferredEvidence reportId={data.report_id} artifactIds={data.deferred_evidence_ids} active={activeTab === "evidence"} />}
            {qualityBlocked ? (
              <section className="v338-reader-blocked">
                <FAEmptyState title="这次没有可阅读的报告" description="本篇缺少可用依据。" />
              </section>
            ) : activeTab === "evidence" && data.deferred_evidence_ids ? (
              qualificationPending ? <StateNotice kind={error ? "error" : "loading"}
                title={error ? "未能重新核对证据包，请刷新报告" : "正在重新核对报告版次…"} /> : null
            ) : tabs.length > 0 ? (
              <ReportArtifactPanel key={`${data.report_id}:${activeTab}:${currentTab?.path ?? "none"}:${Boolean(readerBrief)}:${showOriginal}`}
                tab={currentTab} readerBrief={readerBrief} articleTitle={period ? data.meta.title : undefined} showingOriginal={showOriginal}
                onToggleOriginal={canCompare ? () => setOriginalId(showOriginal ? null : data.report_id) : undefined} />
            ) : (
              <section className="v338-reader-sheet">
                <FAEmptyState title="暂无可用内容页签" description="还没有可阅读的分析、来源或图表。" />
              </section>
            )}
          </div>
        </div>

        <div className="v338-reader-drawers">
          {data.current_context && !isCmeEdition ? <ResearchDetails label="查看独立市场背景">
            <p className="fa-muted-text">背景资料截至 {researchTime(data.current_context.context_as_of)}</p>
            {data.current_context.gold_macro_overview && (
              <ReportGoldMacroOverviewCard data={data} overview={data.current_context.gold_macro_overview} title="背景中的黄金主线" />
            )}
            {data.current_context.market_odds ? (
              <ResearchDetails label="查看当前市场观察摘要">
                {currentMarketContextLines(data.current_context.market_odds).map((line) => <p key={line} className="fa-muted-text">{line}</p>)}
              </ResearchDetails>
            ) : null}
          </ResearchDetails> : null}
          {!qualityBlocked && !isCmeEdition && !isFrozenResearch ? <ResearchDetails label="查看市场比较与观察">
            <ReportMarketOddsMatrix data={data} />
            <ReportMarketObservationCard data={data} />
          </ResearchDetails> : null}
          {data.generation_trace || data.llm_audits.length ? (
            <ResearchDetails label="查看报告记录">
              <ReportGenerationTraceCard data={data} onTabChange={setActiveTab} />
              {data.llm_audits.length > 0 ? (
                <section className="v338-reader-side-card">
                  <div className="v338-reader-audit-head">
                    <div>
                      <div className="v338-reader-audit-title">模型调用审计</div>
                      <div className="v338-reader-audit-copy">本报告关联 {data.llm_audits.length} 次模型调用；页面仅展示模型、状态、时间和规模摘要。</div>
                    </div>
                  </div>
                  <div className="v338-reader-audit-grid">
                    {data.llm_audits.slice(0, 6).map((audit) => (
                      <div key={audit.audit_id} className="v338-reader-audit-item">
                        <div className="v338-reader-audit-row">
                          <span>{callerLabel(audit.caller)}</span>
                          <FAStatusPill tone={auditStatusTone(audit.status)}>{auditStatusLabel(audit.status)}</FAStatusPill>
                        </div>
                        <div>模型：{modelDisplayLabel(audit.model_resolved)} · 提示词 {audit.prompt_char_count} 字符 · 输出 {audit.response_char_count} 字符 · {audit.created_at ?? "未记录时间"}</div>
                      </div>
                    ))}
                    {data.llm_audits.length > 6 ? <div className="v338-reader-audit-copy">另有 {data.llm_audits.length - 6} 条调用摘要。</div> : null}
                  </div>
                </section>
              ) : null}
            </ResearchDetails>
          ) : null}
        </div>
      </div>
    </ReportReader>
  );
}

export default ReportDetailPage;
