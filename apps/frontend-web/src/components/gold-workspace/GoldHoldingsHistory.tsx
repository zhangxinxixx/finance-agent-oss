import { useState, type CSSProperties } from "react";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { WorkbenchEvidenceSource } from "@/hooks/useWorkbenchEvidence";
import { researchDate } from "./goldPresentation";
import { FAStatusPill } from "@/components/shared/FAStatusPill";

export function holdingsPoints(history: MarketMonitorHistoryResponse | null) {
  const source = history?.series_sources?.GLD_HOLDINGS;
  if (source?.source !== "spdr_gld" || source.symbol !== "GLD_gold_holdings_tonnes" || source.unit !== "tonnes") return [];
  return (history?.series ?? []).filter(row => researchDate(row.date))
    .slice().sort((a, b) => Date.parse(a.date) - Date.parse(b.date))
    .filter(row => typeof row.GLD_HOLDINGS === "number" && Number.isFinite(row.GLD_HOLDINGS) && row.GLD_HOLDINGS > 0)
    .map(row => ({ date: row.date, value: row.GLD_HOLDINGS as number }));
}

export function GoldHoldingsHistory({ history }: { history: WorkbenchEvidenceSource<MarketMonitorHistoryResponse> }) {
  const [windowMode, setWindowMode] = useState<"5" | "all">("all");
  const [viewMode, setViewMode] = useState<"chart" | "table">("chart");
  const points = holdingsPoints(history.data);
  const latest = points[points.length - 1];
  if (!latest) return <p className="fa-muted-text" role="status">{history.isLoading ? "正在读取 SPDR 官方持仓历史…" : history.error ? "SPDR 持仓历史读取失败；下方保留已有披露。" : "SPDR 官方持仓历史尚未可用；已有披露不补造连续走势。"}</p>;

  const formatted = (value: number) => value.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const prev = points.length >= 2 ? points[points.length - 2] : null;
  const latestDelta = prev ? +(latest.value - prev.value).toFixed(2) : null;

  const allDeltas = points.slice(1).map((point, i) => {
    const prevPoint = points[i];
    const delta = +(point.value - prevPoint.value).toFixed(2);
    return {
      date: point.date,
      total: point.value,
      delta,
      isLatest: i === points.length - 2,
    };
  });
  const deltas = windowMode === "5" && allDeltas.length > 5 ? allDeltas.slice(-5) : allDeltas;
  const cumulativeDelta = deltas.length > 0
    ? +(deltas.reduce((sum, item) => sum + item.delta, 0)).toFixed(2)
    : null;
  const maxAbsDelta = Math.max(1, ...deltas.map(d => Math.abs(d.delta)), Math.abs(latestDelta ?? 0));
  const domainMax = Math.max(5, Math.ceil(maxAbsDelta * 1.15));

  const chartW = 380;
  const chartH = 96;
  const zeroY = 46;
  const padLeft = 28;
  const padRight = 8;
  const plotW = chartW - padLeft - padRight;
  const maxBarH = 28;

  const slotW = deltas.length > 0 ? plotW / deltas.length : plotW;
  const barW = Math.min(16, Math.max(8, Math.round(slotW * 0.52)));

  return (
    <section className="workbench-holdings-history" aria-label="SPDR 黄金 ETF（GLD）官方持仓历史">
      <div className="workbench-holdings-kpi-bar">
        <div className="workbench-holdings-identity">
          <strong className="workbench-holdings-name">SPDR 黄金 ETF（GLD）</strong>
          <div className="workbench-holdings-kpi__main">
            <span className="workbench-holdings-num">{formatted(latest.value)}</span>
            <span className="workbench-holdings-unit">吨</span>
            <span className="workbench-holdings-date-sub">{latest.date}</span>
          </div>
        </div>

        <div className="workbench-holdings-change-box">
          {latestDelta !== null ? (
            <div className="workbench-holdings-delta-pill">
              <FAStatusPill tone={latestDelta > 0 ? "up" : latestDelta < 0 ? "down" : "neutral"} dot={false}>
                {latestDelta > 0 ? `增仓 +${formatted(latestDelta)} 吨` : latestDelta < 0 ? `减仓 -${formatted(Math.abs(latestDelta))} 吨` : "持平 0.00 吨"}
              </FAStatusPill>
            </div>
          ) : (
            <FAStatusPill tone="dim" dot={false}>首个披露点</FAStatusPill>
          )}
        </div>
      </div>

      {latestDelta !== null ? (
        <div className="workbench-diverging-bar workbench-diverging-bar--holdings">
          <div className="workbench-diverging-bar__track">
            <span className="workbench-diverging-bar__zero" />
            <i
              className={`workbench-diverging-bar__fill ${latestDelta < 0 ? "is-negative" : "is-positive"}`}
              style={{ "--bar-width": `${Math.round(Math.min(46, Math.max(12, (Math.abs(latestDelta) / maxAbsDelta) * 46)))}%` } as CSSProperties}
            />
          </div>
          <span className="sr-only">
            {latestDelta > 0 ? `增仓 +${formatted(latestDelta)} 吨` : latestDelta < 0 ? `减仓 -${formatted(Math.abs(latestDelta))} 吨` : "持平 0.00 吨"}
          </span>
        </div>
      ) : null}

      {history.error ? <p role="status" className="fa-muted-text">历史刷新失败，图表保留上次读数。</p> : history.isLoading ? <p role="status" className="fa-muted-text">正在刷新持仓历史，图表保留上次读数。</p> : null}

      <div className="workbench-holdings-toolbar">
        <div className="workbench-holdings-toolbar__left">
          {allDeltas.length > 5 ? (
            <div className="workbench-segmented workbench-segmented--mini" role="tablist" aria-label="SPDR 披露区间切换">
              <button type="button" role="tab" aria-selected={windowMode === "5"} className={windowMode === "5" ? "is-active" : ""} onClick={() => setWindowMode("5")}>近5期</button>
              <button type="button" role="tab" aria-selected={windowMode === "all"} className={windowMode === "all" ? "is-active" : ""} onClick={() => setWindowMode("all")}>全部 ({allDeltas.length})</button>
            </div>
          ) : null}
          {cumulativeDelta !== null ? (
            <span className={`workbench-holdings-cum-badge ${cumulativeDelta > 0 ? "is-positive" : cumulativeDelta < 0 ? "is-negative" : ""}`}>
              区间累计 {cumulativeDelta > 0 ? `+${formatted(cumulativeDelta)}` : cumulativeDelta < 0 ? `-${formatted(Math.abs(cumulativeDelta))}` : "0.00"} 吨
            </span>
          ) : null}
        </div>
        <div className="workbench-segmented workbench-segmented--mini" role="tablist" aria-label="SPDR 图表与表格切换">
          <button type="button" role="tab" aria-selected={viewMode === "chart"} className={viewMode === "chart" ? "is-active" : ""} onClick={() => setViewMode("chart")}>图表</button>
          <button type="button" role="tab" aria-selected={viewMode === "table"} className={viewMode === "table" ? "is-active" : ""} onClick={() => setViewMode("table")}>表格</button>
        </div>
      </div>

      {viewMode === "chart" ? (
        <div className="workbench-histogram-container" aria-label="SPDR 黄金历次披露增减仓柱状图">
          <svg viewBox={`0 0 ${chartW} ${chartH}`} className="workbench-analysis-svg workbench-histogram-svg" role="img" aria-label="SPDR 官方持金增减仓分布柱状图，绿柱增仓，红柱减仓">
            <line x1={padLeft} x2={chartW - padRight} y1={zeroY} y2={zeroY} className="workbench-axis-line-solid" />
            <text x="4" y={zeroY + 3} className="workbench-axis-tick-zero">0</text>

            {deltas.map((d, index) => {
              const cx = Math.round(padLeft + index * slotW + slotW / 2);
              const bx = Math.round(cx - barW / 2);
              const isUp = d.delta > 0;
              const isDown = d.delta < 0;
              const barH = Math.max(3, Math.round((Math.abs(d.delta) / domainMax) * maxBarH));
              const barY = isUp ? zeroY - barH : zeroY;
              const barColor = isUp ? "var(--up)" : isDown ? "var(--down)" : "var(--brand-cyan)";
              const valY = isUp ? Math.max(9, barY - 3) : Math.min(chartH - 13, barY + barH + 9);
              const valText = `${isUp ? "+" : ""}${Math.abs(d.delta) >= 10 ? d.delta.toFixed(1) : d.delta}`;

              return (
                <g key={d.date} className={`workbench-histogram-bar ${d.isLatest ? "is-latest" : ""}`}>
                  {d.isLatest ? (
                    <rect
                      x={bx - 2}
                      y={barY - 2}
                      width={barW + 4}
                      height={barH + 4}
                      rx="3"
                      fill="none"
                      stroke={barColor}
                      strokeWidth="1.2"
                      strokeDasharray="2,2"
                      opacity="0.8"
                    />
                  ) : null}
                  <rect
                    x={bx}
                    y={barY}
                    width={barW}
                    height={barH}
                    rx="2"
                    fill={barColor}
                    opacity={d.isLatest ? "1" : "0.8"}
                  >
                    <title>{`${d.date}：持仓 ${formatted(d.total)} 吨（${isUp ? "增仓 +" : isDown ? "减仓 " : "持平 "}${d.delta} 吨）`}</title>
                  </rect>
                  <text
                    x={cx}
                    y={valY}
                    textAnchor="middle"
                    className={`workbench-histogram-val ${isUp ? "is-up" : "is-down"}`}
                    fill={barColor}
                  >
                    {valText}
                  </text>
                  <text
                    x={cx}
                    y={chartH - 2}
                    textAnchor="middle"
                    className={`workbench-histogram-date ${d.isLatest ? "is-latest-date" : ""}`}
                  >
                    {d.date.slice(5)}
                  </text>
                </g>
              );
            })}
          </svg>

          <div className="workbench-holdings-legend">
            <span className="workbench-holdings-legend__item"><i className="workbench-legend-indicator is-up" /> 增仓 (+吨)</span>
            <span className="workbench-holdings-legend__item"><i className="workbench-legend-indicator is-down" /> 减仓 (-吨)</span>
            <span className="workbench-holdings-legend__meta">{points.length} 个已采集披露点 · SPDR</span>
          </div>
        </div>
      ) : null}

      <details className="workbench-analysis-detail" open={viewMode === "table"}>
        <summary onClick={(e) => { e.preventDefault(); setViewMode(viewMode === "table" ? "chart" : "table"); }}>查看 SPDR 持仓与增减仓明细</summary>
        <table>
          <thead>
            <tr>
              <th>披露日期</th>
              <th>持仓（吨）</th>
              <th>增减仓变动</th>
              <th>方向</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point, index) => {
              const change = index > 0 ? point.value - points[index - 1].value : null;
              return (
                <tr key={point.date}>
                  <td>{point.date}</td>
                  <td>{formatted(point.value)}</td>
                  <td className={change === null ? "" : change > 0 ? "gold-tone--up" : change < 0 ? "gold-tone--down" : ""}>
                    {change === null ? "—" : `${change > 0 ? "+" : ""}${formatted(change)} 吨`}
                  </td>
                  <td>
                    {change === null ? (
                      <span className="fa-faint-text">基准披露</span>
                    ) : change > 0 ? (
                      <FAStatusPill tone="up" dot={false}>增仓</FAStatusPill>
                    ) : change < 0 ? (
                      <FAStatusPill tone="down" dot={false}>减仓</FAStatusPill>
                    ) : (
                      <FAStatusPill tone="neutral" dot={false}>持平</FAStatusPill>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </details>
    </section>
  );
}
