import { useState } from "react";
import type { CMEOptionsDecisionResponse, CMEOptionsResponse } from "@/types/cme-options";
import { formatCMEExpiryLabel, formatNumber, isFiniteNumber } from "./cmeOptionsFormat";
import { CMEOptionsSurface } from "./CMEOptionsSurface";

function formatSignedNumber(value: number | null | undefined) {
  return value == null ? "—" : `${value > 0 ? "+" : ""}${formatNumber(value)}`;
}

export function CMEOptionsStructureChartPanel({
  snapshot,
  decision,
  selectedExpiry,
}: { snapshot: CMEOptionsResponse; decision?: CMEOptionsDecisionResponse | null; selectedExpiry?: string }) {
  const [chartMode, setChartMode] = useState<"oi" | "delta">("oi");
  const {
    rows,
    hasDeltaComparison,
    coverageScopeLabel,
    tradeDateLabel,
    expiryScopeLabel,
  } = (selectedExpiry
    ? (decision ? decision.presentation?.overview : snapshot.presentation?.overview)?.by_expiry[selectedExpiry]
    : (decision ? decision.presentation?.overview : snapshot.presentation?.overview)?.aggregate)?.structure_chart
    ?? { rows: [], hasDeltaComparison: false, coverageScopeLabel: "预生成数据未提供", tradeDateLabel: snapshot.trade_date, expiryScopeLabel: selectedExpiry ?? "全部到期月" };

  const maxOiScale = Math.max(
    ...rows.flatMap((row) => [row.callOi ?? 0, row.putOi ?? 0, row.totalOi ? Math.round(row.totalOi / 2) : 0]),
    1,
  );
  const maxDeltaScale = Math.max(
    ...rows.flatMap((row) => [Math.abs(row.callDelta ?? 0), Math.abs(row.putDelta ?? 0), Math.abs(row.totalDelta ?? 0)]),
    1,
  );
  const currentAnchor = snapshot.parameters?.report_p0 ?? snapshot.parameters?.p0 ?? decision?.price_context.report_p0 ?? null;

  return (
    <CMEOptionsSurface
      title="持仓集中区与增减仓结构 · 看涨（Call）/ 看跌（Put）"
      action={
        <div className="cme-oi-butterfly-switch" role="group" aria-label="持仓存量与增减仓切换">
          <button
            type="button"
            className={chartMode === "oi" ? "is-active" : ""}
            aria-pressed={chartMode === "oi"}
            onClick={() => setChartMode("oi")}
          >
            持仓集中区 (OI)
          </button>
          <button
            type="button"
            className={chartMode === "delta" ? "is-active" : ""}
            aria-pressed={chartMode === "delta"}
            onClick={() => setChartMode("delta")}
          >
            增减仓结构 (ΔOI)
          </button>
        </div>
      }
      bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}
    >
      <div className="cme-oi-butterfly-meta">
        <span>合约范围：<strong>{expiryScopeLabel}</strong></span>
        <span>单位：<strong>张（手）</strong></span>
        <span>
          {chartMode === "oi"
            ? <>刻度峰值：<strong className="fa-num">{formatNumber(maxOiScale)} 张</strong></>
            : <>变化峰值：<strong className="fa-num">{formatNumber(maxDeltaScale)} 张</strong></>}
        </span>
        <span>覆盖范围：<strong>{coverageScopeLabel}</strong></span>
        <span>交易日：<strong className="fa-num">{tradeDateLabel}</strong></span>
        {isFiniteNumber(currentAnchor) ? <span>GC 报告锚点：<strong className="fa-num">{formatNumber(currentAnchor, 1)} 点</strong></span> : null}
      </div>

      {rows.length === 0 ? (
        <p className="cme-options-muted-note" style={{ padding: "12px 14px", margin: 0 }}>
          {selectedExpiry
            ? `所选到期月 ${formatCMEExpiryLabel(selectedExpiry)} 暂无分行权价持仓结构明细；请切换“全部到期”或参考下方模型 GEX 分布。`
            : "当前快照未返回可绘制的分行权价看涨/看跌持仓分布。"}
        </p>
      ) : chartMode === "delta" && !hasDeltaComparison ? (
        <p className="cme-options-muted-note" style={{ padding: "12px 14px", margin: 0 }}>
          当前交易日快照尚未提供与上一交易日可比的分行权价增减仓（ΔOI）数据，不以存量 OI 替代 ΔOI。请切换回“持仓集中区 (OI)”查看存量结构。
        </p>
      ) : (
        <div className="cme-oi-butterfly-board" role="region" aria-label={chartMode === "oi" ? "持仓集中区镜像图" : "增减仓结构镜像图"}>
          <div className="cme-oi-butterfly-head">
            <span className="is-call">看涨（Call）{chartMode === "oi" ? "持仓量 ←" : "增减仓 ΔOI ←"}</span>
            <span className="is-strike">行权价 / 期限</span>
            <span className="is-put">→ 看跌（Put）{chartMode === "oi" ? "持仓量" : "增减仓 ΔOI"}</span>
          </div>
          {rows.map((row) => {
            const callRaw = chartMode === "oi" ? row.callOi : row.callDelta;
            const putRaw = chartMode === "oi" ? row.putOi : row.putDelta;
            const scaleMax = chartMode === "oi" ? maxOiScale : maxDeltaScale;
            const callMagnitude = isFiniteNumber(callRaw) ? Math.abs(callRaw) : 0;
            const putMagnitude = isFiniteNumber(putRaw) ? Math.abs(putRaw) : 0;
            const callPct = callMagnitude > 0 ? Math.min(100, Math.max((callMagnitude / scaleMax) * 100, 4)) : 0;
            const putPct = putMagnitude > 0 ? Math.min(100, Math.max((putMagnitude / scaleMax) * 100, 4)) : 0;
            const callText = chartMode === "oi" ? formatNumber(row.callOi) : formatSignedNumber(row.callDelta);
            const putText = chartMode === "oi" ? formatNumber(row.putOi) : formatSignedNumber(row.putDelta);
            return (
              <div key={row.key} className="cme-oi-butterfly-row">
                <div className="cme-oi-butterfly-side is-call">
                  <span className="cme-oi-butterfly-val fa-num">{callText} 张</span>
                  <div className="cme-oi-butterfly-track is-call" aria-hidden="true">
                    <i
                      className={`cme-oi-butterfly-bar is-call ${chartMode === "delta" && (row.callDelta ?? 0) < 0 ? "is-decrease" : ""}`.trim()}
                      style={{ width: `${callPct.toFixed(1)}%` }}
                    />
                  </div>
                </div>
                <div className="cme-oi-butterfly-strike">
                  <strong className="fa-num">{formatNumber(row.strike)}</strong>
                  <small>{row.expiryCode ? `${row.expiryCode} · ${row.dominantLabel}` : row.dominantLabel}</small>
                </div>
                <div className="cme-oi-butterfly-side is-put">
                  <div className="cme-oi-butterfly-track is-put" aria-hidden="true">
                    <i
                      className={`cme-oi-butterfly-bar is-put ${chartMode === "delta" && (row.putDelta ?? 0) < 0 ? "is-decrease" : ""}`.trim()}
                      style={{ width: `${putPct.toFixed(1)}%` }}
                    />
                  </div>
                  <span className="cme-oi-butterfly-val fa-num">{putText} 张</span>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </CMEOptionsSurface>
  );
}
