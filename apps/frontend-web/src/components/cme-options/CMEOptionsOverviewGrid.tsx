import { CMEOptionsStructureChartPanel } from "./CMEOptionsStructureChartPanel";
import { readableWarning } from "@/lib/researchReading";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { getStatusLabel, getStatusTone } from "@/components/shared/statusMeta";
import type { CMEOptionsDecisionResponse, CMEOptionsResponse } from "@/types/cme-options";
import { formatCMEExpiryLabel, formatCMEProductLabel, formatNumber, isFiniteNumber, toneStyle, translateDecisionText } from "./cmeOptionsFormat";
import { CMEOptionsSurface } from "./CMEOptionsSurface";

interface CMEOptionsOverviewGridProps {
  snapshot: CMEOptionsResponse;
  wallScores: CMEOptionsResponse["wall_scores"];
  decision?: CMEOptionsDecisionResponse | null;
  selectedExpiry?: string;
}

function reportStatusTone(status: string | undefined) { return getStatusTone(status, "report"); }
function reviewStatusTone(status: string | null | undefined) { return getStatusTone(status, "review"); }
function reviewStatusLabel(status: string | null | undefined) { return getStatusLabel(status, "review"); }
function reportStatusLabel(status: string | undefined) {
  return status === "FINAL" ? "终版" : status === "PRELIM" ? "预览" : status ? "公告状态待确认" : "未提供";
}
function productLabel(product: string | null | undefined) { return formatCMEProductLabel(product); }
function formatGex(value: number | null | undefined) {
  return isFiniteNumber(value) ? `${(value / 100000000).toFixed(2)}亿` : "—";
}
function formatRange(min: number | null | undefined, max: number | null | undefined) {
  return min == null || max == null ? "—" : `${formatNumber(min)}–${formatNumber(max)} 点`;
}

export function CMEOptionsOverviewGrid({ snapshot, decision, selectedExpiry }: CMEOptionsOverviewGridProps) {
  const observedRows = (snapshot.observed_open_interest ?? []).filter(row => !selectedExpiry || row.expiry === selectedExpiry);
  if (snapshot.observation_only) return (
    <CMEOptionsSurface title="所选快照持仓观测" bodyStyle={{ padding: 0, background: "var(--bg-surface)" }}>
      <p className="cme-options-muted-note px-3.5 py-2.5 border-b border-[var(--border-faint)] m-0">
        下表为已读取合约的持仓。这批还没有完整研究，暂不能给出 GEX、隐含波动率、期权墙或策略方向。月度合计见下方公告核对。
      </p>
      <div className="cme-decision-table-wrap">
        <table className="cme-decision-table cme-decision-table--compact">
          <thead><tr><th>到期月</th><th>类型</th><th>合约数</th><th>观测持仓</th></tr></thead>
          <tbody>{observedRows.map((row) => (
            <tr key={`${row.expiry}-${row.side}`}>
              <th>{formatCMEExpiryLabel(row.expiry)}</th>
              <td>{row.side === "CALL" ? "看涨" : row.side === "PUT" ? "看跌" : "未知"}</td>
              <td className="fa-num">{formatNumber(row.contracts)}</td>
              <td className="fa-num">{formatNumber(row.open_interest)}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      {observedRows.length === 0 ? <p role="status" className="cme-decision-empty">所选到期月没有可展示的持仓观测。</p> : null}
    </CMEOptionsSurface>
  );
  // A decision must carry its own variant-specific persisted interpretation.
  // Absence never permits raw snapshot/decision fields to become browser prose.
  const projection = decision ? decision.presentation?.overview : snapshot.presentation?.overview;
  const overview = selectedExpiry ? projection?.by_expiry[selectedExpiry] : projection?.aggregate;
  if (!overview) return (
    <CMEOptionsSurface title="结构判断工作台">
      <p role="status">{selectedExpiry ? "所选到期月预生成展示内容未就绪。" : "预生成展示内容未就绪。"}</p>
    </CMEOptionsSurface>
  );
  const analysis = snapshot.analysis;
  const primarySummary = translateDecisionText(overview.primary_summary.text);
  const primarySummaryLabel = overview.primary_summary.label;
  const riskNotices = overview.risk_notices;
  const levelCards = overview.level_cards;
  const valueRows = overview.value_rows;
  const reportHighlights = overview.report_highlights;
  const reportBasis = overview.report_basis;
  const analystReadout = overview.analyst_readout;
  const analysisRange = overview.analysis_range;
  const nearInsight = overview.near_expiry ? snapshot.presentation?.by_expiry[overview.near_expiry] : null;
  const distributionInsight = overview.distribution_expiry ? snapshot.presentation?.by_expiry[overview.distribution_expiry] : null;
  return (
    <div className="cme-options-overview-layout">
      {selectedExpiry ? (
        <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-2 text-[length:var(--type-caption)] text-[var(--fg-3)]">
          {`当前总览已限定到期月 ${formatCMEExpiryLabel(selectedExpiry)}。墙位与聚合净伽马仍按接口返回的快照聚合口径展示。`}
        </div>
      ) : null}
      <main className="cme-options-overview-main">
        <CMEOptionsStructureChartPanel snapshot={snapshot} decision={decision} selectedExpiry={selectedExpiry} />
        <p className="cme-options-readout-summary-strip"><span>结构读盘结论</span>{primarySummary}</p>
        <CMEOptionsSurface title="结构判断工作台" bodyStyle={{ display: "grid", gap: 10, background: "var(--bg-card-inner)" }}>
          <section className="cme-options-decision-board" aria-label="期权结构总览">
            <div className="cme-options-decision-cell cme-options-decision-cell--range">
              <span className="cme-options-mini-label">{selectedExpiry ? "当前到期月影响区间" : "近月影响区间"}</span>
              <strong className="cme-options-range-value fa-num">
                {formatRange(analysisRange.min, analysisRange.max)}
              </strong>
              <span className="cme-options-cell-detail">区间口径：{analysisRange.source}</span>
            </div>

            <div className="cme-options-decision-cell">
              <span className="cme-options-mini-label">看涨（Call）模型 GEX</span>
              <strong className="cme-options-decision-value fa-num">{formatGex(nearInsight?.callGex)}</strong>
              <span className="cme-options-cell-detail cme-options-cell-detail--important">最高点位 {formatNumber(nearInsight?.callTop?.strike)}</span>
            </div>

            <div className="cme-options-decision-cell">
              <span className="cme-options-mini-label">看跌（Put）模型 GEX</span>
              <strong className="cme-options-decision-value fa-num">{formatGex(nearInsight?.putGex)}</strong>
              <span className="cme-options-cell-detail cme-options-cell-detail--important">最高点位 {formatNumber(nearInsight?.putTop?.strike)}</span>
            </div>

            <div className="cme-options-decision-cell cme-options-decision-cell--judgement">
              <span className="cme-options-mini-label cme-options-mini-label--important">{selectedExpiry ? "当前到期月判断" : "近月判断"} · {nearInsight ? formatCMEExpiryLabel(nearInsight.expiry) : "—"}</span>
              <strong className="cme-options-decision-title">{nearInsight?.dominance ?? "—"}</strong>
              <span className="cme-options-cell-detail">{nearInsight?.direction ?? "—"}</span>
            </div>
          </section>

          <section className="cme-options-thesis-panel">
            <div className="cme-options-thesis-copy">
              <span className="cme-options-mini-label">{primarySummaryLabel}</span>
              <p>{primarySummary}</p>
            </div>

            <div className="cme-options-far-panel">
              <div className="cme-options-section-heading">
                <span>{selectedExpiry ? "当前到期月模型 GEX 分布" : "远月模型 GEX 分布"}</span>
                <strong>{distributionInsight ? `${formatCMEExpiryLabel(distributionInsight.expiry)} · ${distributionInsight.dominance}` : selectedExpiry ? "所选到期月无数据" : "无远月数据"}</strong>
              </div>
              {distributionInsight ? (
                <>
                  <div className="cme-options-far-grid">
                    <div className="cme-options-far-cell cme-options-far-cell--wide">
                      <span>模型分布</span>
                      <strong>{distributionInsight.dominance}</strong>
                      <small>净伽马 {formatGex(distributionInsight.netGex)} / 总量 {formatGex(distributionInsight.totalGex)}</small>
                    </div>
                    <div className="cme-options-far-cell">
                      <span>看涨（Call）GEX 最高点</span>
                      <strong className="fa-num">{formatNumber(distributionInsight.callTop?.strike)}</strong>
                      <small>{formatGex(distributionInsight.callTop?.value)}</small>
                    </div>
                    <div className="cme-options-far-cell">
                      <span>看跌（Put）GEX 最高点</span>
                      <strong className="fa-num">{formatNumber(distributionInsight.putTop?.strike)}</strong>
                      <small>{formatGex(distributionInsight.putTop?.value)}</small>
                    </div>
                  </div>
                  {distributionInsight.partial ? <p className="cme-options-muted-note">部分字段未提供；最高点仅比较已提供数值，缺失行保留在伽马敞口明细。</p> : null}
                  <div className="cme-options-far-tags">
                    {distributionInsight.totalTop.map((item) => (
                      <span key={`${distributionInsight.expiry}-${item.strike}`}>
                        {formatNumber(item.strike)} / {formatGex(item.value)}
                      </span>
                    ))}
                  </div>
                  {distributionInsight.skewNote ? <p className="cme-options-muted-note">{distributionInsight.skewNote}</p> : null}
                </>
              ) : (
                <p className="cme-options-muted-note">{selectedExpiry ? "当前快照未返回所选到期月伽马分布。" : "当前快照未返回远月伽马分布。"}</p>
              )}
            </div>
          </section>
        </CMEOptionsSurface>

        <CMEOptionsSurface title="关键价位矩阵" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
          <div className="cme-options-level-grid">
            {levelCards.map((level) => {
              const tone = toneStyle(level.tone);
              return (
                <div key={level.label} className="cme-options-level-card">
                  <span style={{ color: tone.text }}>{level.label}</span>
                  <strong className="fa-num">{translateDecisionText(level.value)}</strong>
                  <p>{translateDecisionText(level.detail)}</p>
                </div>
              );
            })}
          </div>
        </CMEOptionsSurface>

        <CMEOptionsSurface title="分析师读盘" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
          <div className="cme-options-readout-grid">
            {analystReadout.map((row) => {
              const tone = toneStyle(row.tone);
              return (
                <div key={row.label} className="cme-options-readout-card">
                  <span style={{ color: tone.text }}>{row.label}</span>
                  <strong>{translateDecisionText(row.value)}</strong>
                  <p>{translateDecisionText(row.detail)}</p>
                </div>
              );
            })}
          </div>
        </CMEOptionsSurface>
      </main>

      <aside className="cme-options-overview-rail">
        <CMEOptionsSurface title="风险与可信度" bodyStyle={{ display: "grid", gap: 10, background: "var(--bg-card-inner)" }}>
          <div className="cme-options-status-row">
            {analysis?.fact_review_status ? (
              <FAStatusPill tone={reviewStatusTone(analysis.fact_review_status)}>
                {reviewStatusLabel(analysis.fact_review_status)}
              </FAStatusPill>
            ) : null}
            <FAStatusPill tone={reportStatusTone(snapshot.data_source.status)}>{reportStatusLabel(snapshot.data_source.status)}</FAStatusPill>
            <FAStatusPill tone="neutral">{productLabel(snapshot.data_source.product)}</FAStatusPill>
          </div>

          <div className="cme-options-rail-block cme-options-rail-block--risk">
            <span className="cme-options-mini-label">风险提示（全部）</span>
            {riskNotices.length > 0 ? (
              <div className="space-y-1">
                {riskNotices.map((risk) => <p key={risk}>{translateDecisionText(risk)}</p>)}
              </div>
            ) : <p>—</p>}
          </div>

          <div className="cme-options-rail-block">
            <span className="cme-options-mini-label">CME 报告基准</span>
            <strong>{readableWarning(reportBasis.summary)}</strong>
            <p>{reportBasis.detail}</p>
          </div>

          <div className="cme-options-rail-list">
            {reportHighlights.map((row) => {
              const tone = toneStyle(row.tone);
              return (
                <div key={row.label} className="cme-options-rail-row">
                  <div>
                    <span style={{ color: tone.text }}>{row.label}</span>
                    <strong className="fa-num">{translateDecisionText(row.value)}</strong>
                  </div>
                  <p>{translateDecisionText(row.detail)}</p>
                </div>
              );
            })}
          </div>

          <div className="cme-options-rail-list">
            {valueRows.map((row) => (
              <div key={row.label} className="cme-options-rail-row cme-options-rail-row--important">
                <div>
                  <span>{row.label}</span>
                  <strong className="fa-num">{translateDecisionText(row.value)}</strong>
                </div>
                <p>{translateDecisionText(row.detail)}</p>
              </div>
            ))}
          </div>

          <div className="cme-options-count-grid">
            <div>
              <span>待复核</span>
              <strong className="fa-num">{analysis?.pending_review_count == null ? "—" : `${analysis.pending_review_count} 项`}</strong>
            </div>
          </div>
        </CMEOptionsSurface>
      </aside>
    </div>
  );
}
