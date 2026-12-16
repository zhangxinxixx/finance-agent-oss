import { ResearchDetails } from "@/components/shared/ResearchDetails";
import type { ComponentProps } from "react";
import { Shield } from "lucide-react";
import { GammaProfile, StructureDecisionPanel } from "@/components/cme-options/CMEOptionsDecisionWorkspace";
import { ChangeTable, ExposurePanel, GEXBreakdown, IVSkewTable, PriceLadder, SkewPanel } from "@/components/cme-options/CMEOptionsGammaPanels";
import { CMEOptionsOverviewGrid } from "@/components/cme-options/CMEOptionsOverviewGrid";
import { CMEOptionsRightColumn } from "@/components/cme-options/CMEOptionsRightColumn";
import { CMEOptionsSurface } from "@/components/cme-options/CMEOptionsSurface";
import { formatCMEProductLabel, formatNumber, resolveDirectionalWall, translateDecisionText, translateEvidence, translateIntent } from "@/components/cme-options/cmeOptionsFormat";
import { GammaZeroCard } from "@/components/cme-options/GammaZeroCard";
import { OptionsWallTable } from "@/components/cme-options/OptionsWallTable";
import { SourceTracePanel } from "@/components/cme-options/SourceTracePanel";
import type { FAStatusTone } from "@/components/shared/FAStatusPill";
import { getStatusLabel, getStatusTone } from "@/components/shared/statusMeta";
import { LoadingSkeleton } from "@/components/shared/LoadingSkeleton";
import type { CMEOptionsDecisionResponse, CMEOptionsResponse } from "@/types/cme-options";
type SourceTraceItems = ComponentProps<typeof SourceTracePanel>["sourceTrace"];
export type CMEOptionsTab = "overview" | "snapshot-overview" | "gex-gamma" | "wall-map" | "scenario" | "data-trace";

export function sourceLabel(source: "api" | "mock" | "unavailable") {
  return getStatusLabel(source, "source");
}

export function sourceTone(source: "api" | "mock" | "unavailable"): FAStatusTone {
  return getStatusTone(source, "source");
}

export function reportStatusTone(status: string | undefined): FAStatusTone {
  return getStatusTone(status, "report");
}

export function reportStatusLabel(status: string | undefined): string {
  if (status === "FINAL") return "终版";
  if (status === "PRELIM") return "预览";
  return getStatusLabel(status, "report");
}

export function reviewStatusTone(status: string | null | undefined): FAStatusTone {
  return getStatusTone(status, "review");
}

export function reviewStatusLabel(status: string | null | undefined): string {
  return getStatusLabel(status, "review");
}

export function CMEOptionsLoadingShell() {
  return (
    <div className="space-y-3">
      <LoadingSkeleton variant="page" />
      <div className="grid gap-3 xl:grid-cols-2">
        <LoadingSkeleton variant="table" rows={6} />
        <LoadingSkeleton variant="panel" rows={7} />
      </div>
    </div>
  );
}

export function CMEOptionsIntentSummary({ snapshot }: { snapshot: CMEOptionsResponse | null }) {
  if (!snapshot?.intent) return null;

  const intentType = translateIntent(snapshot.intent.type);
  const confidence = snapshot.intent.confidence;
  const confidenceLabel = confidence === null || confidence === undefined ? "—" : `${Math.round(confidence * 100)}/100（非概率）`;
  const scoreLabel = snapshot.intent.score === null || snapshot.intent.score === undefined
    ? null
    : `评分 ${snapshot.intent.score.toLocaleString("en-US", { maximumFractionDigits: 4 })}（评分，非概率）`;
  const evidence = snapshot.intent.evidence ?? [];
  const localizedEvidence = evidence.map((ev) => translateEvidence(ev));
  const evidenceLabel = localizedEvidence.length > 0 ? localizedEvidence.join(" / ") : "未提供意图证据";

  return (
    <div
      className="cme-options-intent-summary"
      style={{
        borderColor: "var(--fa-important-border)",
        background: "var(--fa-important-soft)",
      }}
    >
      <div className="flex items-center gap-2">
        <Shield size={13} className="text-[var(--fa-important)]" />
        <div className="flex items-center gap-1.5">
          <span className="fa-compact-label">当前意图</span>
          <span className="cme-options-intent-title">{intentType}</span>
        </div>
      </div>
      <div
        className="cme-options-intent-evidence"
        style={{
          maxWidth: 420,
          overflow: "visible",
          textOverflow: "clip",
          whiteSpace: "normal",
        }}
      >
        {evidenceLabel}
      </div>
      <div className="flex items-center gap-1.5">
        <span className="cme-options-intent-score fa-num">{confidenceLabel}</span>
        <span className="cme-options-intent-score-unit">置信度</span>
        {scoreLabel ? <span className="cme-options-intent-score-unit">{scoreLabel}</span> : null}
      </div>
    </div>
  );
}

function CMEScenarioFallbackSurface({
  snapshot,
  wallScores,
}: {
  snapshot: CMEOptionsResponse;
  wallScores: CMEOptionsResponse["wall_scores"];
}) {
  const callWall = resolveDirectionalWall(snapshot, wallScores, "CALL");
  const putWall = resolveDirectionalWall(snapshot, wallScores, "PUT");
  const gammaZero = snapshot.gex?.netgex_aggregate?.gamma_zero?.price ?? null;
  const reportAnchor = snapshot.parameters?.report_p0 ?? snapshot.parameters?.p0 ?? null;
  return (
    <CMEOptionsSurface title="三路径情景推演（主路径 / 备选 / 失效）" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
      <div className="cme-decision-structure-summary">
        <div>
          <span>黄金期货（GC）报告锚点</span>
          <strong className="fa-num">{formatNumber(reportAnchor, 1)} 点</strong>
          <small>仅作 CME 期权结构锚点，非实时现货</small>
        </div>
        <div>
          <span>伽马零点</span>
          <strong className="fa-num">{formatNumber(gammaZero, 1)} 点</strong>
          <small>{translateDecisionText(snapshot.gex?.netgex_aggregate?.gamma_zero?.method ?? "模型推导值")}</small>
        </div>
        <div>
          <span>上方看涨压制墙</span>
          <strong className="fa-num">{formatNumber(callWall?.strike)} 点</strong>
          <small>突破与回撤确认关键位</small>
        </div>
        <div>
          <span>下方看跌支撑墙</span>
          <strong className="fa-num">{formatNumber(putWall?.strike)} 点</strong>
          <small>防守与失守失效参考位</small>
        </div>
      </div>
      <div className="px-3.5 py-3 text-[length:var(--type-body-sm)] text-[var(--fg-3)]">
        当前交易日未返回可对齐的后端三路径决策读模型（<code>scenario_paths</code>），本页不前端拼凑触发或失效路径；请结合右侧后端综合判断与下方波动率偏斜（IV Skew）辅助证据核对。
      </div>
    </CMEOptionsSurface>
  );
}

function CMEDataTraceSummarySurface({
  snapshot,
  decision,
}: {
  snapshot: CMEOptionsResponse;
  decision?: CMEOptionsDecisionResponse | null;
}) {
  const warnings = [
    ...(snapshot.data_quality?.warnings ?? []),
    ...(decision?.data_quality.warnings ?? []),
    ...(snapshot.calibration?.calibration_warnings ?? []),
  ].filter((item, index, list) => item && list.indexOf(item) === index);
  const expiries = snapshot.data_source?.expiries ?? [];
  return (
    <CMEOptionsSurface title="数据溯源与质量对账核验" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
      <div className="cme-decision-structure-summary">
        <div>
          <span>原始来源与品种</span>
          <strong>{formatCMEProductLabel(snapshot.data_source?.product)}</strong>
          <small>{snapshot.data_source?.source_url ? "CME 官方 Daily Bulletin" : "数据库期权快照"}</small>
        </div>
        <div>
          <span>交易日 / 历史字段</span>
          <strong className="fa-num">{snapshot.trade_date || "—"}</strong>
          <small>旧 report_date（未核验公告日）：{snapshot.data_source?.report_date ?? "—"}</small>
        </div>
        <div>
          <span>公告版本状态</span>
          <strong>{reportStatusLabel(snapshot.data_source?.status)}（{snapshot.data_source?.status ?? "未标注"}）</strong>
          <small>{snapshot.data_source?.status === "FINAL" ? "仅公告终版阶段，不代表 TOTAL 或模型合格" : "预览版或状态待核对"}</small>
        </div>
        <div>
          <span>样本行数与覆盖期限</span>
          <strong className="fa-num">{formatNumber(snapshot.data_source?.row_count)} 行 / {formatNumber(expiries.length)} 个到期月</strong>
          <small>溯源记录：{formatNumber(snapshot.source_trace?.length ?? 0)} 条</small>
        </div>
      </div>
      {warnings.length > 0 ? (
        <div className="border-t border-[var(--border-faint)] bg-[var(--fa-important-soft)] px-3.5 py-2.5 text-[length:var(--type-body-sm)] text-[var(--fg-2)]">
          <strong className="mr-2 text-[var(--fa-important)]">记录时来源提示：</strong>
          <span>{warnings.map((item) => translateDecisionText(item)).join("；")}</span>
        </div>
      ) : (
        <div className="border-t border-[var(--border-faint)] px-3.5 py-2 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          该版记录未返回额外警告；不代表 TOTAL 已核验。独立质量见页头，以下为完整溯源记录。
        </div>
      )}
    </CMEOptionsSurface>
  );
}

export function renderCMEOptionsTabContent({
  snapshot,
  activeTab,
  wallScores,
  selectedExpiry,
  decision,
}: {
  snapshot: CMEOptionsResponse;
  activeTab: CMEOptionsTab;
  wallScores: CMEOptionsResponse["wall_scores"];
  selectedExpiry: string | undefined;
  decision?: CMEOptionsDecisionResponse | null;
}) {
  const reportAnchor = snapshot.parameters?.report_p0 ?? snapshot.parameters?.p0 ?? null;

  if (activeTab === "overview" || activeTab === "snapshot-overview") {
    return (
      <div className="cme-options-tab-stack">
        <CMEOptionsOverviewGrid
          snapshot={snapshot}
          wallScores={wallScores}
          decision={decision}
        />
      </div>
    );
  }

  if (activeTab === "gex-gamma") {
    return (
      <div className="cme-options-tab-grid cme-options-tab-grid--left-rail">
        <div className="cme-options-tab-stack">
          <GammaZeroCard netGexAggregate={snapshot.gex?.netgex_aggregate} decisionGamma={decision?.gamma_summary} presentation={snapshot.presentation} />
          <ChangeTable snapshot={snapshot} />
        </div>
        <div className="cme-options-tab-stack">
          {decision && decision.gamma_profile.price_grid.length > 0 ? (
            <CMEOptionsSurface title="模型净伽马敞口曲线（NetGEX Profile）" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
              <GammaProfile decision={decision} />
            </CMEOptionsSurface>
          ) : null}
          <GEXBreakdown snapshot={snapshot} selectedExpiry={selectedExpiry} />
          <ResearchDetails label="查看多维敞口明细（Delta / Vega / Theta）">
            <ExposurePanel snapshot={snapshot} selectedExpiry={selectedExpiry} />
          </ResearchDetails>
        </div>
      </div>
    );
  }

  if (activeTab === "wall-map") {
    return (
      <div className="cme-options-tab-grid cme-options-tab-grid--wall-map">
        <div className="cme-options-tab-stack">
          <PriceLadder supportResistance={snapshot.support_resistance} currentPrice={reportAnchor} />
        </div>
        <div className="cme-options-tab-stack">
          <OptionsWallTable wallScores={wallScores} selectedExpiry={selectedExpiry} />
        </div>
      </div>
    );
  }

  if (activeTab === "scenario") {
    return (
      <div className="cme-options-tab-grid cme-options-tab-grid--right-rail">
        <div className="cme-options-tab-stack">
          {decision ? (
            <StructureDecisionPanel decision={decision} />
          ) : (
            <CMEScenarioFallbackSurface snapshot={snapshot} wallScores={wallScores} />
          )}
          <SkewPanel snapshot={snapshot} />
          <IVSkewTable snapshot={snapshot} selectedExpiry={selectedExpiry} />
          <ResearchDetails label="查看多维敞口分布（辅助参考）">
            <ExposurePanel snapshot={snapshot} selectedExpiry={selectedExpiry} />
          </ResearchDetails>
        </div>
        <CMEOptionsRightColumn snapshot={snapshot} decision={decision} />
      </div>
    );
  }

  return (
    <div className="cme-options-tab-grid cme-options-tab-grid--right-rail">
      <div className="cme-options-tab-stack">
        <CMEDataTraceSummarySurface snapshot={snapshot} decision={decision} />
        <SourceTracePanel sourceTrace={(snapshot.source_trace ?? []) as SourceTraceItems} />
      </div>
      <CMEOptionsRightColumn snapshot={snapshot} decision={decision} />
    </div>
  );
}
