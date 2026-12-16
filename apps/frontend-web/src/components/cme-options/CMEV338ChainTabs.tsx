import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useCMEModelExpiries } from "../../hooks/useCMEModelExpiries";
import { useCMEOptionsChain } from "../../hooks/useCMEOptionsChain";
import type {
  CMEOptionsChainItem,
  CMEOptionsChainSortBy,
  CMEOptionsDecisionResponse,
  CMEOptionsResponse,
} from "../../types/cme-options";
import {
  CMEAggregateChanges, CMEExpiryChanges, CMEPathList, CMEWallChanges, comparisonDates,
} from "./CMEReportReadings";
import { wallTypeLabel } from "./OptionsWallTableParts";
import { pairedFiniteSegments } from "../charts/AnalysisChart";
import {
  DeltaOiChart,
  GammaProfileChart,
  KeyLevelsChart,
  isGcFuturesCoordinate,
  roleLabel,
  OiDistributionChart,
} from "./CMEOptionsEvidenceCharts";
import {
  compareNullableNumbers,
  ivPoints,
  formatCMEExpiryLabel,
  formatCompactNumber,
  formatNumber,
  fmtSigned,
  resolveDirectionalWall,
  translateDecisionText,
  translateIntent,
} from "./cmeOptionsFormat";
import {
  aggregateObservedOpenInterest,
  compareExpiries,
  dedupeSortedExpiries,
  expirySortKey,
  resolveCMEActiveExpiryScope,
  sumObservedOpenInterest,
} from "./cmeExpiryScope";
import type { useCMEOptionsPageData } from "../../hooks/useCMEOptionsPageData";
import type { CMEQualityState } from "../../types/cme-quality";
import { CME_INTENTS, cmeIntent, type CMEV338Tab } from "./cmeV338Config";

function formatPrice(value: number | null | undefined, digits = 2): string {
  return formatNumber(value, digits);
}

function OptionSideLabel({ value }: { value: string | null }) {
  const side = value?.toUpperCase();
  if (side?.includes("PUT")) return <span data-option-side="PUT">看跌</span>;
  if (side?.includes("CALL")) return <span data-option-side="CALL">看涨</span>;
  return side === "BALANCED" ? "相同" : value || "—";
}

function translateGammaRegime(regime: string | null | undefined): string {
  if (regime === "negative_gamma") return "负 Gamma（波动放大）";
  if (regime === "positive_gamma") return "正 Gamma（波动受抑）";
  if (regime === "neutral") return "中性 Gamma";
  if (regime === "flip_zone") return "机制未判定（处于翻转带）";
  return "机制未判定";
}

export interface CMEV338SharedProps {
  snapshot: CMEOptionsResponse;
  decision: CMEOptionsDecisionResponse | null;
  selectedExpiry?: string;
  onSelectExpiry: (expiry?: string) => void;
  onNavigateTab: (tab: CMEV338Tab, strikeFilter?: string, expiry?: string) => void;
  windowUsd: number;
  onWindowChange: (width: number) => void;
  strikeQuery?: string;
  onStrikeQueryChange?: (value: string) => void;
}

export function resolveAnchorPrice(
  snapshot: CMEOptionsResponse,
  decision: CMEOptionsDecisionResponse | null,
  selectedExpiry?: string,
): { price: number | null; label: string } {
  if (selectedExpiry) {
    const expSummary = snapshot.gex?.by_expiry?.[selectedExpiry]?.summary;
    const fVal = expSummary?.forward_price ?? expSummary?.f_value ?? decision?.price_context?.model_f?.[selectedExpiry];
    if (typeof fVal === "number" && Number.isFinite(fVal)) {
      return { price: fVal, label: `${formatCMEExpiryLabel(selectedExpiry)} 期货锚点` };
    }
  }
  const reportP0 = decision?.price_context?.report_p0 ?? snapshot.parameters?.report_p0 ?? snapshot.parameters?.f_value ?? snapshot.parameters?.p0;
  if (typeof reportP0 === "number" && Number.isFinite(reportP0)) {
    return { price: reportP0, label: "公告 GC 期货基准" };
  }
  return { price: null, label: "锚点待确认" };
}

function fmtPctRatio(put: number | null | undefined, call: number | null | undefined): string {
  if (typeof put !== "number" || typeof call !== "number" || !Number.isFinite(put) || !Number.isFinite(call) || call <= 0) {
    return "—";
  }
  return (put / call).toFixed(3);
}

/** Unified strike-level rows merged from real backend decision & snapshot fields. */
export interface UnifiedStrikeRow {
  key: string;
  expiry: string;
  strike: number;
  callOi: number | null;
  putOi: number | null;
  totalOi: number | null;
  deltaOi: number | null;
  volume: number | null;
  pnt: number | null;
  wallScore: number | null;
  dominantSide: string | null;
}

function OiHeaders() {
  return <>
    <th data-option-side="PUT">看跌 OI</th>
    <th data-option-side="CALL">看涨 OI</th>
    <th>总 OI</th>
  </>;
}

function OiCells({ row }: { row: Pick<UnifiedStrikeRow, "putOi" | "callOi" | "totalOi"> }) {
  return <>
    <td data-option-side={row.putOi !== null ? "PUT" : undefined}>{formatNumber(row.putOi)}</td>
    <td data-option-side={row.callOi !== null ? "CALL" : undefined}>{formatNumber(row.callOi)}</td>
    <td>{formatNumber(row.totalOi)}</td>
  </>;
}

export function buildUnifiedStrikeRows(
  snapshot: CMEOptionsResponse,
  decision: CMEOptionsDecisionResponse | null,
  selectedExpiry?: string,
): UnifiedStrikeRow[] {
  const map = new Map<string, UnifiedStrikeRow>();
  const addOrMerge = (expiry: string, strike: number, patch: Partial<UnifiedStrikeRow>) => {
    const key = `${expiry}|${strike}`;
    const prev = map.get(key) ?? {
      key,
      expiry,
      strike,
      callOi: null,
      putOi: null,
      totalOi: null,
      deltaOi: null,
      volume: null,
      pnt: null,
      wallScore: null,
      dominantSide: null,
    };
    map.set(key, {
      ...prev,
      callOi: patch.callOi ?? prev.callOi,
      putOi: patch.putOi ?? prev.putOi,
      totalOi: patch.totalOi ?? prev.totalOi,
      deltaOi: patch.deltaOi ?? prev.deltaOi,
      volume: patch.volume ?? prev.volume,
      pnt: patch.pnt ?? prev.pnt,
      wallScore: patch.wallScore ?? prev.wallScore,
      dominantSide: patch.dominantSide ?? prev.dominantSide,
    });
  };

  const anchor = resolveAnchorPrice(snapshot, decision, selectedExpiry);
  const center = resolveWindowCenter(anchor.price, decision).center;
  const isReasonableStrike = (strike: number): boolean => {
    if (!Number.isFinite(strike) || strike <= 0) return false;
    if (center !== null && center > 0) {
      return strike >= center * 0.5 && strike <= center * 1.5;
    }
    return strike < 7000;
  };

  for (const row of [...(decision?.large_oi_levels ?? []), ...(decision?.nearby_large_oi_levels ?? [])]) {
    if (typeof row.strike !== "number" || !isReasonableStrike(row.strike)) continue;
    addOrMerge(row.expiry || "ALL", row.strike, {
      callOi: row.call_oi,
      putOi: row.put_oi,
      totalOi: row.total_oi,
      deltaOi: row.total_oi_change,
      volume: row.volume,
      dominantSide: row.dominant_side,
    });
  }

  for (const ws of snapshot.wall_scores ?? []) {
    if (typeof ws.strike !== "number" || !isReasonableStrike(ws.strike)) continue;
    const expiry = ws.expiry ?? "ALL";
    addOrMerge(expiry, ws.strike, {
      totalOi: ws.oi,
      deltaOi: ws.delta_oi,
      pnt: ws.pnt,
      wallScore: ws.wall_score,
      dominantSide: ws.side ?? null,
    });
  }

  for (const chg of [
    ...(decision?.oi_change_rankings?.largest_increases ?? []),
    ...(decision?.oi_change_rankings?.largest_decreases ?? []),
  ]) {
    if (typeof chg.strike !== "number" || !isReasonableStrike(chg.strike)) continue;
    // A ranking describes one leg. Its change, volume and PNT are not strike totals.
    const side = chg.option_type.toUpperCase();
    if (side === "CALL" || side === "PUT") {
      addOrMerge(chg.expiry || "ALL", chg.strike, side === "PUT" ? { putOi: chg.current_oi } : { callOi: chg.current_oi });
    }
  }

  const all = [...map.values()].sort((a, b) => a.strike - b.strike || a.expiry.localeCompare(b.expiry));
  return selectedExpiry ? all.filter((r) => r.expiry === selectedExpiry) : all;
}

/** Physical-strike XY SVG chart matching v3.3.8 c335XY aesthetics. */
function StrikeXYChart({
  rows,
  metric,
  anchor,
}: {
  rows: UnifiedStrikeRow[];
  metric: "oi" | "delta" | "volume";
  anchor: number | null;
}) {
  const strikePoints = useMemo(() => {
    const byStrike = new Map<number, { strike: number; put: number | null; call: number | null; total: number | null }>();
    const sum = (previous: number | null | undefined, observed: number | null): number | null =>
      previous === null || observed === null ? null : (previous ?? 0) + observed;
    for (const r of rows) {
      const prev = byStrike.get(r.strike);
      byStrike.set(r.strike, {
        strike: r.strike,
        put: sum(prev?.put, r.putOi),
        call: sum(prev?.call, r.callOi),
        total: sum(prev?.total, metric === "oi" ? r.totalOi : metric === "delta" ? r.deltaOi : r.volume),
      });
    }
    return [...byStrike.values()].sort((a, b) => a.strike - b.strike);
  }, [rows, metric]);

  const width = 860;
  const height = 248;
  const L = 66;
  const R = 26;
  const T = 20;
  const B = 34;

  const xs = strikePoints.map((p) => p.strike);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  const unit = metric === "oi" ? "张 (OI)" : metric === "delta" ? "张 (ΔOI)" : "张 (成交)";
  const series = (metric === "oi"
    ? [
        { name: "看跌 OI", color: "var(--cme-put)", values: strikePoints.map((p) => p.put) },
        { name: "看涨 OI", color: "var(--cme-call)", values: strikePoints.map((p) => p.call) },
      ]
    : [{
        name: metric === "delta" ? "行权价 ΔOI" : "行权价成交",
        color: metric === "delta" ? "var(--chart-gold)" : "var(--chart-emerald)",
        values: strikePoints.map((p) => p.total),
      }]).map((s) => ({ ...s, segments: pairedFiniteSegments(xs, s.values) }));
  const vals = series.flatMap((s) => s.segments.flat().map((p) => p.y));
  if (vals.length === 0) {
    return <div className="c335-empty-inline">当前行权价范围内所选指标暂缺。</div>;
  }
  const lo = Math.min(0, ...vals);
  const hi = Math.max(0, ...vals);
  const y0 = lo;
  const y1 = hi === lo ? 1 : hi;

  const X = (x: number) => L + 14 + (x1 === x0 ? 0.5 : (x - x0) / (x1 - x0)) * (width - L - R - 28);
  const minStep = Math.min(...xs.slice(1).map((x, i) => x - xs[i]));
  const spacing = xs.length === 1 ? 12 : Math.min(16, 0.38 * (X(x0 + minStep) - X(x0)));
  const ticks = [x0];
  for (const x of xs) {
    if (X(x) - X(ticks[ticks.length - 1]) > 50 && X(x1) - X(x) > 50) ticks.push(x);
  }
  if (x0 !== x1) ticks.push(x1);
  const Y = (y: number) => T + ((y1 - y) / (y1 - y0 || 1)) * (height - T - B);

  return (
    <div>
      <div className="c335-chart-legend">
        {series.map((s) => (
          <span key={s.name} className="c335-legend-item">
            <i className="c335-legend-swatch" style={{ background: s.color }} />
            {s.name}
          </span>
        ))}
        {anchor !== null && (
          <span className="c335-legend-item">
            <i className="c335-legend-swatch c335-legend-swatch--dashed" />
            GC 基准 {formatPrice(anchor, 1)}
          </span>
        )}
      </div>
      <div className="c335-chart-box">
        <svg viewBox={`0 0 ${width} ${height}`} className="c335-chart-svg cme-e1-chart-svg" role="img" aria-label={`行权价${unit}分布图`}>
          <text x={L} y={13} className="c335-axis-label">{unit}</text>
          {[0, 1, 2, 3, 4].map((i) => {
            const v = y0 + ((y1 - y0) * i) / 4;
            const y = Y(v);
            return (
              <g key={i}>
                <line x1={L} x2={width - R} y1={y} y2={y} className="c335-grid-line" />
                <text x={L - 8} y={y + 4} textAnchor="end" className="c335-axis-label">
                  {formatCompactNumber(v, "", 1)}
                </text>
              </g>
            );
          })}
          {y0 <= 0 && y1 >= 0 && (
            <line x1={L} x2={width - R} y1={Y(0)} y2={Y(0)} className="c335-zero-line" />
          )}
          {ticks.map(x => (
            <text key={x} x={X(x)} y={height - 14} textAnchor="middle" className="c335-axis-label">{x}</text>
          ))}
          <text x={width - R} y={height - 2} textAnchor="end" className="c335-axis-label">GC 行权价</text>
          {anchor !== null && anchor >= x0 && anchor <= x1 && (
            <line
              x1={X(anchor)}
              x2={X(anchor)}
              y1={T}
              y2={height - B}
              stroke="var(--c335-gold)"
              strokeWidth="1.5"
              strokeDasharray="5 4"
            />
          )}
          {series.map((s, i) => (
            <g key={s.name}>
              {s.segments.flat().map(({ x, y }) => {
                const cx = X(x) + (i - (series.length - 1) / 2) * (spacing + 1);
                return <g key={x}>
                  <rect x={cx - spacing / 2} y={Math.min(Y(0), Y(y))} width={spacing} height={Math.abs(Y(y) - Y(0))}
                    fill={s.color} fillOpacity={metric === "oi" ? 1 : 0.74} rx={1.5} />
                  <circle cx={cx} cy={Y(y)} r={Math.min(2.2, spacing / 2)} fill={s.color} />
                </g>;
              })}
            </g>
          ))}
          {xs.map((x, index) => {
            const left = index === 0 ? L : (X(xs[index - 1]) + X(x)) / 2;
            const right = index === xs.length - 1 ? width - R : (X(x) + X(xs[index + 1])) / 2;
            const readings = series.map(({ name, values }) =>
              `${name} ${values[index] === null ? "暂缺" : `${formatNumber(values[index])} 张`}`);
            return (
              <rect key={x} x={left} y={T} width={right - left} height={height - T - B} fill="transparent">
                <title>{`行权价 ${x} · ${readings.join(" · ")}`}</title>
              </rect>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

function resolveWindowCenter(
  anchorPrice: number | null,
  decision: CMEOptionsDecisionResponse | null,
): { center: number | null; isFallback: boolean } {
  if (anchorPrice !== null && Number.isFinite(anchorPrice)) {
    return { center: anchorPrice, isFallback: false };
  }
  const activeStrikes = [
    ...(decision?.oi_change_rankings?.largest_increases ?? []),
    ...(decision?.oi_change_rankings?.largest_decreases ?? []),
  ]
    .map((x) => x.strike)
    .filter((s): s is number => typeof s === "number" && Number.isFinite(s) && s > 500 && s < 8000)
    .sort((a, b) => a - b);
  if (activeStrikes.length === 0) return { center: null, isFallback: false };
  const mid = Math.floor(activeStrikes.length / 2);
  const median = activeStrikes.length % 2 === 1
    ? activeStrikes[mid]
    : (activeStrikes[mid - 1] + activeStrikes[mid]) / 2;
  return { center: median, isFallback: true };
}

/* ── 1. 持仓与成交 (structure) ────────────────────────────────────────────── */
function aggregateGamma(snapshot: CMEOptionsResponse, decision: CMEOptionsDecisionResponse | null) {
  const aggregate = snapshot.gex?.netgex_aggregate;
  const netGex = aggregate?.net_gex ?? null;
  const gammaDecision = netGex !== null && decision?.gamma_summary?.net_gex === netGex ? decision : null;
  const gamma = gammaDecision?.gamma_summary;
  const gammaZero = netGex === null ? null : gamma?.gamma_zero ?? aggregate?.gamma_zero?.price ?? null;
  return { netGex, gammaDecision, gammaZero, gamma };
}

function ReportLevels({ snapshot, decision, quality, onNavigateTab, selectedExpiry }:
  Pick<CMEV338SharedProps, "snapshot" | "decision" | "onNavigateTab" | "selectedExpiry"> & { quality: CMEQualityState }) {
  const { netGex, gammaZero, gamma } = aggregateGamma(snapshot, decision);
  const band = gamma?.flip_band;
  const anchor = resolveAnchorPrice(snapshot, decision);
  const coverage = quality?.data?.model.recorded_conventions;
  const nearest = (["CALL", "PUT"] as const).map(side => {
    const wall = resolveDirectionalWall(snapshot, snapshot.wall_scores, side);
    const level = side === "CALL" ? snapshot.support_resistance?.resistance?.[0] : snapshot.support_resistance?.support?.[0];
    const directional = wall?.strike != null && wall.source !== "support_resistance";
    const name = directional
      ? (side === "CALL" ? "看涨" : "看跌") + (wall.source === "gex" ? " GEX 峰" : "墙")
      : side === "CALL" ? "最近阻力" : "最近支撑";
    return {
      side: directional ? side : undefined, name, strike: wall?.strike ?? level?.strike,
      expiry: wall?.expiry ?? undefined, distance: wall?.strike != null ? wall.distancePct : level?.distance_pct,
    };
  });
  const primary = (decision?.key_levels ?? []).filter(level =>
    isGcFuturesCoordinate(level.coordinate_space) && level.strike !== null &&
    ["primary_resistance", "primary_support"].includes(level.structural_role_at_report)
  ).map(level => ({
    name: roleLabel(level.structural_role_at_report), side: undefined, strike: level.strike,
    distance: level.report_distance_pct, expiry: level.expiry_scope === "aggregate" ? undefined : level.expiry_scope,
  }));
  const levels = [...nearest, ...primary].map(({ side, name, strike, expiry, distance }) => {
    const target = expiry ?? selectedExpiry;
    const roleTone = /支撑/.test(name) ? "support" : /阻力/.test(name) ? "resistance" : undefined;
    return <tr key={`${name}-${expiry}-${strike}`}>
      <th scope="row" data-option-side={side} data-level-role={roleTone}>{name}{expiry && <small> · {expiry}</small>}</th>
      <td data-level-role={roleTone}>{formatNumber(strike)}</td>
      <td>{distance == null ? "—" : fmtSigned(distance, 2) + "%"}</td>
      <td>{strike != null && <button type="button" className="c335-text-link"
        id={`cme-level-${name}-${target}-${strike}`}
        aria-label={`查${name} ${strike} ${target ?? "各月"}逐档明细`}
        onClick={() => onNavigateTab("chain", String(strike), target)}>逐档 →</button>}</td>
    </tr>;
  });
  const gexTone = netGex === null ? undefined : netGex > 0 ? "pos" : netGex < 0 ? "neg" : undefined;
  return <section className="ws-panel cme-report-levels" aria-label="GC 报告关键位">
    <div className="ws-panel-head">
      <h2>GC 报告关键位</h2>
      <span className="ws-panel-sub">报告合并 · 美元/盎司</span>
    </div>
    <div className="cme-gc-anchor"><span>期货基准</span><strong>{formatPrice(anchor.price)}</strong>
      <button className="c335-text-link" type="button" onClick={() => onNavigateTab("walls")}>动态墙位 →</button>
    </div>
    <table>
      <thead><tr><th>位置</th><th>价格</th><th>距基准</th><th>明细</th></tr></thead>
      <tbody>
        {levels}
        <tr><th scope="row" data-level-role="gamma">Gamma 零点</th><td data-level-role="gamma">{formatPrice(gammaZero, 1)}</td>
          <td colSpan={2}>{band ? `翻转带 ${formatPrice(band.lower, 1)}–${formatPrice(band.upper, 1)}` : "翻转带未提供"}</td></tr>
      </tbody>
    </table>
    <div className="cme-model" data-gex-tone={gexTone}>
      <span>净 GEX 估计</span>
      <strong className={gexTone === "pos" ? "c335-pos" : gexTone === "neg" ? "c335-neg" : undefined}>
        {netGex === null ? "—" : formatCompactNumber(netGex, "美元", 2, true)}
      </strong>
      <button className="c335-text-link" type="button" onClick={() => onNavigateTab("gex")}>敞口曲线 →</button>
    </div>
    <p className="fa-label">GC 变动 1% · 模型敞口，做市商实际仓位未知</p>
    <button className="cme-coverage" type="button" onClick={() => onNavigateTab("quality")}>
      Black-76 {typeof coverage?.black76_rows === "number" ? formatNumber(coverage.black76_rows) + " 行" : "覆盖待核对"}
      {typeof coverage?.proxy_rows === "number" && ` · 代理 ${formatNumber(coverage.proxy_rows)} 行`} · 核验记录 →
    </button>
  </section>;
}

function chainRow(item: CMEOptionsChainItem) {
  const dominantSide = item.call_oi === null || item.put_oi === null ? null
    : item.call_oi > item.put_oi ? "CALL" : item.call_oi < item.put_oi ? "PUT" : "BALANCED";
  return {
    key: `${item.expiry}|${item.strike}`, expiry: item.expiry, strike: item.strike, dominantSide,
    putOi: item.put_oi, callOi: item.call_oi, totalOi: item.total_oi, deltaOi: item.delta_oi,
    volume: item.volume, pnt: item.pnt, wallScore: item.wall_score,
    callIv: item.call_iv, putIv: item.put_iv, gex: item.gex,
  };
}

type DistributionMetric = "oi" | "delta" | "volume";

function chainRevision(snapshot: CMEOptionsResponse, id: string | null | undefined) {
  if (!snapshot.snapshot_id || !id) return "unverified";
  return snapshot.snapshot_id === id ? "aligned" : "mismatch";
}

function chainScopeLabel(aligned: boolean, band?: { min: number; max: number } | null) {
  const edition = aligned ? "与快照同版" : "按交易日独立查询，修订版未核对";
  return band ? `${edition} · 收录行权价 ${formatNumber(band.min)}–${formatNumber(band.max)}` : edition;
}

export function CMEV338StructureTab({
  snapshot, decision, selectedExpiry, onSelectExpiry, onNavigateTab, quality, bulletin, chainWindow,
  metric = "oi", onMetricChange, windowUsd = 200, onWindowChange,
}: CMEV338SharedProps & {
  quality: CMEQualityState;
  bulletin: ReactNode;
  chainWindow: ReturnType<typeof useCMEOptionsPageData>["chainWindow"];
  metric: DistributionMetric;
  onMetricChange: (value: DistributionMetric) => void;
}) {
  const [showAllObservedExpiries, setShowAllObservedExpiries] = useState(false);

  useEffect(() => {
    setShowAllObservedExpiries(false);
  }, [snapshot.trade_date, selectedExpiry]);

  const expiryScope = useMemo(
    () => resolveCMEActiveExpiryScope(snapshot, decision),
    [snapshot, decision],
  );
  const activeExpiries = expiryScope.activeExpiries;

  const allObservedRows = useMemo(
    () =>
      aggregateObservedOpenInterest(
        (snapshot.observed_open_interest?.length ?? 0) > 0
          ? snapshot.observed_open_interest
          : snapshot.active_observed_open_interest,
      ),
    [snapshot.observed_open_interest, snapshot.active_observed_open_interest],
  );

  const activeObservedRows = useMemo(() => {
    if ((snapshot.active_observed_open_interest?.length ?? 0) > 0) {
      return aggregateObservedOpenInterest(snapshot.active_observed_open_interest);
    }
    const activeSet = new Set(activeExpiries);
    const filtered = allObservedRows.filter((row) => activeSet.has(row.expiry));
    return filtered.length > 0 ? filtered : allObservedRows.slice(0, 3);
  }, [snapshot.active_observed_open_interest, allObservedRows, activeExpiries]);

  const displayedObservedRows = useMemo(() => {
    if (showAllObservedExpiries) return allObservedRows;
    if (selectedExpiry) {
      return allObservedRows.filter((row) => row.expiry === selectedExpiry);
    }
    return activeObservedRows;
  }, [showAllObservedExpiries, selectedExpiry, allObservedRows, activeObservedRows]);

  const hiddenObservedCount = Math.max(0, allObservedRows.length - activeObservedRows.length);

  const anchor = resolveAnchorPrice(snapshot, decision, selectedExpiry);
  const windowCenter = useMemo(
    () => resolveWindowCenter(anchor.price, decision),
    [anchor.price, decision],
  );
  const allRows = useMemo(
    () => buildUnifiedStrikeRows(snapshot, decision, selectedExpiry),
    [snapshot, decision, selectedExpiry],
  );
  const revision = chainRevision(snapshot, chainWindow?.data?.snapshotId);
  const chain = chainWindow?.isError || revision === "mismatch" ? null : chainWindow?.data;
  const plotAnchor = chain ? chain.anchor : anchor.price;
  const windowedRows = useMemo(() => {
    if (chain) return chain.items.map(chainRow);
    if (chainWindow?.isPending) return [];
    const center = windowCenter.center;
    if (!windowUsd || center === null) return allRows;
    return allRows.filter((r) => Math.abs(r.strike - center) <= windowUsd);
  }, [chain, chainWindow?.isPending, allRows, windowUsd, windowCenter.center]);

  const scopedOi = selectedExpiry
    ? decision?.oi_by_expiry?.find((item) => item.expiry === selectedExpiry)
    : decision?.oi_summary;
  const decisionPutOi = scopedOi?.put.current ?? null;
  const decisionCallOi = scopedOi?.call.current ?? null;
  const decisionTotalOi = scopedOi?.total.current ?? null;

  const observedKpiTotals = useMemo(() => {
    if (allObservedRows.length === 0 && activeObservedRows.length === 0) {
      return { putOi: null, callOi: null, totalOi: null, totalContracts: null, expiryCount: 0 };
    }
    if (selectedExpiry) {
      const fromAll = sumObservedOpenInterest(allObservedRows, [selectedExpiry]);
      if (fromAll.expiryCount > 0) return fromAll;
      return sumObservedOpenInterest(activeObservedRows, [selectedExpiry]);
    }
    if (activeObservedRows.length > 0) {
      return sumObservedOpenInterest(activeObservedRows);
    }
    return sumObservedOpenInterest(allObservedRows, activeExpiries);
  }, [allObservedRows, activeObservedRows, selectedExpiry, activeExpiries]);

  const usingObservedOiFallback =
    decisionPutOi === null &&
    decisionCallOi === null &&
    decisionTotalOi === null &&
    (observedKpiTotals.totalOi !== null || observedKpiTotals.putOi !== null || observedKpiTotals.callOi !== null);

  const putOi = usingObservedOiFallback ? observedKpiTotals.putOi : decisionPutOi;
  const putDelta = usingObservedOiFallback ? null : (scopedOi?.put.delta ?? null);
  const callOi = usingObservedOiFallback ? observedKpiTotals.callOi : decisionCallOi;
  const callDelta = usingObservedOiFallback ? null : (scopedOi?.call.delta ?? null);
  const totalOi = usingObservedOiFallback ? observedKpiTotals.totalOi : decisionTotalOi;
  const totalDelta = usingObservedOiFallback ? null : (scopedOi?.total.delta ?? null);

  // 分月对比可能包含仅上期存在的到期月，合计范围以当期快照为准。
  const aggregateMonths = snapshot.observation_only
    ? activeObservedRows.map(row => row.expiry)
    : dedupeSortedExpiries(snapshot.data_source.expiries);
  const scope = aggregateMonths.join(" / ") || "合约范围待核对";
  const previousDate = scopedOi?.comparison_status === "available" ? decision?.meta?.previous_trade_date : null;
  const topTableRows = useMemo(() => {
    const magnitude = (row: UnifiedStrikeRow) => metric === "oi" ? row.totalOi : metric === "volume" ? row.volume
      : row.deltaOi === null ? null : Math.abs(row.deltaOi);
    return [...windowedRows]
      .sort((a, b) => compareNullableNumbers(magnitude(a), magnitude(b), "desc"))
      .slice(0, 16)
      .sort((a, b) => a.strike - b.strike);
  }, [windowedRows, metric]);

  const summary = decision?.structure_summary;
  const comparison = aggregateGamma(snapshot, decision).gammaDecision?.gamma_changes;
  const scopeOi = quality?.data?.selected_oi_scope;
  const comparableScope = !selectedExpiry && !usingObservedOiFallback && scopeOi &&
    dedupeSortedExpiries(scopeOi.expiries).join() === aggregateMonths.join();
  const hypothesis = cmeIntent(decision?.intent_summary?.type);
  const missingMonth = selectedExpiry && !scopedOi && !usingObservedOiFallback && !allRows.length;
  const oiLabel = snapshot.observation_only ? "主力合并" : "研究合计";
  return (
    <div className="c335-view cme-overview">
      <div className="ws-inline-head">
        <div className="cme-scope">
          <h2 className="fa-section-title">{snapshot.observation_only ? "持仓观测" : "研究持仓"}</h2>
          <span className="fa-muted-text">
            {selectedExpiry ?? scope}
            {snapshot.observation_only && !selectedExpiry && ` · 公告共 ${expiryScope.totalCount} 个到期月`} · 单位为张
            {previousDate && !usingObservedOiFallback && ` · 较 ${previousDate}`}
          </span>
        </div>
        {activeExpiries.length > 0 && <div className="seg" role="group" aria-label="选择期权到期月">
          <button type="button" className={!selectedExpiry ? "active" : ""} aria-pressed={!selectedExpiry}
            onClick={() => onSelectExpiry(undefined)}>
            {oiLabel}{aggregateMonths.length > 0 && ` · ${aggregateMonths.length} 个到期月`}
          </button>
          {activeExpiries.map(exp => (
            <button key={exp} type="button" className={selectedExpiry === exp ? "active" : ""}
              aria-pressed={selectedExpiry === exp} onClick={() => onSelectExpiry(exp)}>{formatCMEExpiryLabel(exp)}</button>
          ))}
        </div>}
      </div>

      {!(missingMonth && chain) && <div className="ws-metrics cme-oi-metrics">
        {([
          [snapshot.observation_only ? "总持仓 OI" : "研究样本 OI", totalOi, totalDelta],
          ["看涨 OI", callOi, callDelta, "CALL"],
          ["看跌 OI", putOi, putDelta, "PUT"],
        ] as const).map(([label, value, delta, side]) => (
          <div key={label}>
            <span data-option-side={side}>{label}</span>
            <strong data-option-side={value !== null ? side : undefined}>{formatNumber(value)}</strong>
            <small data-delta={typeof delta === "number" && delta !== 0 ? (delta > 0 ? "up" : "down") : undefined}>
              {snapshot.observation_only && !selectedExpiry && !side ? "预览观测汇总 · " : ""}ΔOI {fmtSigned(delta)}
            </small>
          </div>
        ))}
        <div><span>看跌 / 看涨 · PCR</span><strong>{fmtPctRatio(putOi, callOi)}</strong>
          <small>{usingObservedOiFallback ? "持仓观测" : chain ? "研究快照" : `${allRows.length} 个已观测行权价`}</small>
        </div>
      </div>}

      {!snapshot.observation_only && <>
        {comparableScope && <div className="cme-oi-scope">
          <span>同月公告合计 <b>{formatNumber(scopeOi.bulletin_oi)} 张</b> · 含所选月全部行权价</span>
          {scopeOi.research_oi !== null && totalOi !== null && scopeOi.research_oi !== totalOi
            ? <span className="cme-caution">记录的研究样本量与当前读数不同，暂不比较</span>
            : scopeOi.outside_band_oi !== null
              ? <span>其中入库行权价范围外 {formatNumber(scopeOi.outside_band_oi)} 张</span>
              : scopeOi.bulletin_oi !== totalOi && <span>研究持仓只含样本内合约，本版未记录差额原因</span>}
          <button className="c335-text-link" type="button" onClick={() => onNavigateTab("quality")}>核对口径 →</button>
        </div>}
        {!missingMonth && summary?.summary && <div className="cme-judgment" data-gamma-regime={decision?.gamma_summary?.regime ?? undefined}>
          <strong>{selectedExpiry && "报告合并判断 · "}{translateDecisionText(summary.summary)}</strong>
          {hypothesis && <button type="button" className="c335-text-link" onClick={() => onNavigateTab("flow")}>
            资金假设 · {hypothesis.name} →
          </button>}
          {summary.execution_note && <span>{translateDecisionText(summary.execution_note)}</span>}
          {decision && comparison && (comparison.net_gex_change_1d !== null || comparison.gamma_zero_change_1d !== null) &&
            <div className="cme-daily-changes">
              <span>报告合并 · {comparisonDates(snapshot, decision)}</span>
              {comparison.net_gex_change_1d !== null && <b className={comparison.net_gex_change_1d > 0 ? "c335-pos" : comparison.net_gex_change_1d < 0 ? "c335-neg" : undefined}>净 GEX 变化 {formatCompactNumber(comparison.net_gex_change_1d, "美元", 2, true)}</b>}
              {comparison.gamma_zero_change_1d !== null && <b className={comparison.gamma_zero_change_1d > 0 ? "c335-pos" : comparison.gamma_zero_change_1d < 0 ? "c335-neg" : undefined}>Gamma 零点变化 {fmtSigned(comparison.gamma_zero_change_1d, 1)} 美元/盎司</b>}
            </div>}
        </div>}
        <div className="c335-grid-wide cme-distribution">
          <section className="ws-panel">
            <div className="ws-panel-head">
              <h2>{chain || chainWindow?.isPending ? "公告链" : "研究重点档位"} · {metric === "oi" ? "OI" : metric === "delta" ? "ΔOI" : "成交量"} 分布
                {chain && chain.expiries.length > 0 && ` · ${chain.expiries.length} 个到期月`}
              </h2>
              <div className="c335-panel-actions">
                <select aria-label="行权价窗口" className="c335-input" value={windowCenter.center === null ? 0 : windowUsd}
                  disabled={windowCenter.center === null} onChange={e => onWindowChange(Number(e.target.value))}>
                  {[100, 200, 500, 0].map(width => <option key={width} value={width}>{width ? `±${width} USD` : "全部档位"}</option>)}
                </select>
                <div className="seg" role="group" aria-label="切换分布指标">
                  {([["oi", "OI"], ["delta", "ΔOI"], ["volume", "成交"]] as const).map(([value, label]) =>
                    <button type="button" key={value} className={metric === value ? "active" : ""} aria-pressed={metric === value}
                      onClick={() => onMetricChange(value)}>{label}</button>)}
                </div>
              </div>
            </div>
            {chainWindow?.isPending ? <div className="c335-empty-inline" role="status">正在读取公告链…</div>
              : windowedRows.length ? <StrikeXYChart rows={windowedRows} metric={metric} anchor={plotAnchor} />
              : <div className="c335-empty-inline">{selectedExpiry ? formatCMEExpiryLabel(selectedExpiry) : "当前窗口"}暂无行权价级明细。</div>}
            <div className="cme-plot-note">
              {chain ? <span>{chain.expiries.join(" / ")} · {windowedRows.length} 条 · {chainScopeLabel(revision === "aligned", chain.strikeBand)}</span>
                : !chainWindow?.isPending && <span className="cme-caution">
                  {revision === "mismatch" && "公告链与研究快照的修订版不同。"}
                  {chainWindow?.isError && "公告链读取失败。"}仅列研究快照记录，未提供的字段留空。
                  {windowCenter.isFallback && `按活跃 ΔOI 中位 ${formatPrice(windowCenter.center, 1)} 取窗。`}
                </span>}
              <button className="c335-text-link" type="button" onClick={() => onNavigateTab("chain", "")}>
                {selectedExpiry ? `查 ${selectedExpiry} 全链明细` : "查全链明细"} →
              </button>
            </div>
          </section>
          {missingMonth ? <section className="ws-panel cme-month">
            <h2 className="fa-section-title">{selectedExpiry} · 分月研究未覆盖</h2>
            <p className="fa-body-text">{selectedExpiry} 缺少本版分月持仓和重点档位。该月的公告链可单独查询。</p>
            {chain && <div className="ws-metrics">
              <div><span>该月持仓（张）</span><strong>{formatNumber(chain.month?.total_oi)}</strong><small>公告链收录范围</small></div>
              <div><span>窗口持仓（张）</span><strong>{formatNumber(chain.windowOi)}</strong><small>{chain.items.length} 档</small></div>
            </div>}
            <button type="button" className="c335-text-link" onClick={() => onSelectExpiry(undefined)}>返回研究合计 →</button>
          </section> : <ReportLevels snapshot={snapshot} decision={decision} quality={quality}
            selectedExpiry={selectedExpiry} onNavigateTab={onNavigateTab} />}
        </div>
      </>}

      {!snapshot.observation_only && !missingMonth && !!decision?.scenario_paths?.length && (
        <details className="cme-more cme-scenarios">
          <summary>报告情景 · {decision.scenario_paths.map(path => translateDecisionText(path.label)).join("　/　")}</summary>
          <CMEPathList paths={decision.scenario_paths} />
        </details>
      )}
      {bulletin}

      {snapshot.observation_only && allObservedRows.length > 0 && (
        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>所选快照持仓观测</h2>
            <div className="c335-panel-actions">
              <span className="ws-panel-sub">当前显示 {displayedObservedRows.length} 个月</span>
              {hiddenObservedCount > 0 && (
                <button
                  type="button"
                  className="c335-btn c335-btn--sm"
                  onClick={() => setShowAllObservedExpiries((v) => !v)}
                >
                  {showAllObservedExpiries ? "仅看主力月" : `展开全部 ${hiddenObservedCount} 个远月`}
                </button>
              )}
            </div>
          </div>
          <div className="c335-table-wrap">
            <table className="c335-table">
              <thead>
                <tr>
                  <th>到期月</th>
                  <OiHeaders />
                  <th>OI PCR</th>
                  <th>合约数</th>
                </tr>
              </thead>
              <tbody>
                {displayedObservedRows.map((row) => (
                  <tr key={row.expiry}>
                    <td className="c335-num-strong">{formatCMEExpiryLabel(row.expiry)}</td>
                    <OiCells row={row} />
                    <td>{fmtPctRatio(row.putOi, row.callOi)}</td>
                    <td>{formatNumber(row.totalContracts)}</td>
                  </tr>
                ))}
                {displayedObservedRows.length === 0 && (
                  <tr><td colSpan={6} className="c335-empty-cell">所选到期月暂无持仓观测。</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!selectedExpiry && decision && (decision.oi_by_expiry?.length ?? 0) > 0 && (
        <details className="cme-more">
          <summary>分月对照 · OI 分布与双侧增减仓</summary>
          <div className="cme-reading-charts">
            <OiDistributionChart decision={decision} />
            <DeltaOiChart decision={decision} />
          </div>
        </details>
      )}

      {topTableRows.length > 0 && <section className="ws-panel">
        <div className="ws-panel-head">
          <h2>{chain ? "公告链" : "研究快照"}窗口明细 · 按所选指标取前 16 档</h2>
          <span className="ws-panel-sub">共 {topTableRows.length} 档</span>
        </div>
        <div className="c335-table-wrap">
          <table className="c335-table">
            <thead>
              <tr>
                <th>行权价 K</th>
                <th>到期月</th>
                <th>距锚点</th>
                <OiHeaders />
                <th>{chain ? "公告" : "研究"} ΔOI</th>
                <th>成交量</th>
                <th>逐档</th>
              </tr>
            </thead>
            <tbody>
              {topTableRows.map((row) => (
                <tr key={row.key}>
                  <td className="c335-num-strong">{formatPrice(row.strike, 0)}</td>
                  <td>{formatCMEExpiryLabel(row.expiry)}</td>
                  <td>{plotAnchor !== null ? fmtSigned(row.strike - plotAnchor, 1) : "—"}</td>
                  <OiCells row={row} />
                  <td className={row.deltaOi && row.deltaOi > 0 ? "c335-pos" : row.deltaOi && row.deltaOi < 0 ? "c335-neg" : ""}>
                    {fmtSigned(row.deltaOi)}
                  </td>
                  <td>{formatNumber(row.volume)}</td>
                  <td>
                    <button
                      type="button"
                      className="c335-text-link"
                      id={`cme-row-${row.key}`}
                      aria-label={`查 ${row.expiry} ${row.strike} 逐档明细`}
                      onClick={() => onNavigateTab("chain", String(row.strike), row.expiry === "ALL" ? undefined : row.expiry)}
                    >
                      定位 →
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>}
    </div>
  );
}

/* ── 2. 合约与移仓 (contracts) ────────────────────────────────────────────── */
export function CMEV338ContractsTab({
  snapshot,
  decision,
  onNavigateTab,
}: CMEV338SharedProps) {
  const [showAllExpiries, setShowAllExpiries] = useState(false);

  useEffect(() => {
    setShowAllExpiries(false);
  }, [snapshot.trade_date]);

  const expiryScope = useMemo(
    () => resolveCMEActiveExpiryScope(snapshot, decision),
    [snapshot, decision],
  );

  const allContractRows = useMemo(() => {
    const decisionRows = decision?.oi_by_expiry ?? [];
    if (decisionRows.length > 0) {
      return [...decisionRows]
        .sort((a, b) => compareExpiries(a.expiry, b.expiry))
        .map((row) => ({
          expiry: row.expiry,
          putOi: row.put.current,
          putDelta: row.put.delta,
          callOi: row.call.current,
          callDelta: row.call.delta,
          totalOi: row.total.current,
          totalDelta: row.total.delta,
          isObservation: false,
        }));
    }
    const observed = aggregateObservedOpenInterest(
      (snapshot.observed_open_interest?.length ?? 0) > 0
        ? snapshot.observed_open_interest
        : snapshot.active_observed_open_interest,
    );
    return observed.map((row) => ({
      expiry: row.expiry,
      putOi: row.putOi,
      putDelta: null as number | null,
      callOi: row.callOi,
      callDelta: null as number | null,
      totalOi: row.totalOi,
      totalDelta: null as number | null,
      isObservation: true,
    }));
  }, [decision?.oi_by_expiry, snapshot.observed_open_interest, snapshot.active_observed_open_interest]);

  const activeExpirySet = useMemo(
    () => new Set(expiryScope.activeExpiries),
    [expiryScope.activeExpiries],
  );

  const activeContractRows = useMemo(() => {
    const matched = allContractRows.filter((row) => activeExpirySet.has(row.expiry));
    return matched.length > 0 ? matched : allContractRows.slice(0, 3);
  }, [allContractRows, activeExpirySet]);

  const visibleContractRows = showAllExpiries ? allContractRows : activeContractRows;
  const hiddenRowCount = Math.max(0, allContractRows.length - activeContractRows.length);

  const activeCount = activeContractRows.length;


  const rawRollItems = decision?.roll_summary?.items ?? [];
  const rollItems = rawRollItems
    .filter((r) => activeExpirySet.size === 0 || (activeExpirySet.has(r.near_expiry) && activeExpirySet.has(r.far_expiry)))
    .sort((a, b) => expirySortKey(a.near_expiry) - expirySortKey(b.near_expiry));
  const rawSnapRolls = snapshot.roll_signals ?? snapshot.calibration?.expiry_roll_signal ?? [];
  const snapRolls = rawSnapRolls
    .filter((r) => activeExpirySet.size === 0 || (activeExpirySet.has(r.near_expiry) && activeExpirySet.has(r.far_expiry)))
    .sort((a, b) => expirySortKey(a.near_expiry) - expirySortKey(b.near_expiry));
  const hiddenRollCount = Math.max(0, rawRollItems.length - rollItems.length);
  const nearExp = activeContractRows[0];
  const farExp = activeContractRows[1];
  const previousDate = decision?.meta.comparison_status === "available" ? decision.meta.previous_trade_date : null;

  return (
    <div className="c335-view">
      <div className="ws-metrics">
        <div>
          <span>近月总持仓</span>
          <strong>{formatCompactNumber(nearExp?.totalOi, "", 2)}</strong>
          <small>
            {nearExp
              ? `${formatCMEExpiryLabel(nearExp.expiry)} · ${nearExp.isObservation ? "预览观测 · ΔOI —" : `ΔOI ${fmtSigned(nearExp.totalDelta)}`}`
              : "暂无近月数据"}
          </small>
        </div>
        <div>
          <span>次月总持仓</span>
          <strong>{formatCompactNumber(farExp?.totalOi, "", 2)}</strong>
          <small>
            {farExp
              ? `${formatCMEExpiryLabel(farExp.expiry)} · ${farExp.isObservation ? "预览观测 · ΔOI —" : `ΔOI ${fmtSigned(farExp.totalDelta)}`}`
              : "暂无次月数据"}
          </small>
        </div>
        <div>
          <span>活跃到期月</span>
          <strong>{activeCount}</strong>
          <small>{hiddenRowCount && snapshot.observation_only
            ? `共 ${allContractRows.length} 个公告月 · 已隐藏 ${hiddenRowCount} 个低流动性远月`
            : activeContractRows.map(row => row.expiry).join(" / ") || "缺少分月数据"}</small>
        </div>
        <div>
          <span>跨月对比</span>
          <strong>{rollItems.length ? `${rollItems.length} 组` : "—"}</strong>
          <small>{previousDate ? `较 ${previousDate} 研究样本` : "缺少可比研究样本"}</small>
        </div>
      </div>

      <section className="ws-panel">
        <div className="ws-panel-head">
          <h2>各到期月持仓、增减仓与模型参数对照</h2>
          <div className="c335-panel-actions">
            {allContractRows.length > 0 && (
              <span className="ws-panel-sub">
                {showAllExpiries
                  ? `已展开全部 ${allContractRows.length} 个到期月`
                  : `主力 ${activeContractRows.length} 月${hiddenRowCount > 0 ? ` · 已隐藏 ${hiddenRowCount} 个远月` : ""}`}
              </span>
            )}
            {hiddenRowCount > 0 && (
              <button
                type="button"
                className="c335-btn c335-btn--sm"
                onClick={() => setShowAllExpiries((v) => !v)}
              >
                {showAllExpiries ? "仅看主力月" : `显示全部 ${allContractRows.length} 个到期月`}
              </button>
            )}
          </div>
        </div>
        <div className="c335-table-wrap">
          <table className="c335-table">
            <thead>
              <tr>
                <th>期权月</th>
                <th><span data-option-side="PUT">看跌 OI</span> / ΔOI</th>
                <th><span data-option-side="CALL">看涨 OI</span> / ΔOI</th>
                <th>总 OI / ΔOI</th>
                <th>OI PCR</th>
                <th>期货锚点 F</th>
                <th>净 GEX</th>
                <th>ATM IV</th>
              </tr>
            </thead>
            <tbody>
              {visibleContractRows.map((row) => {
                const gexItem = snapshot.gex?.by_expiry?.[row.expiry];
                const fVal = gexItem?.summary?.forward_price ?? gexItem?.summary?.f_value ?? decision?.price_context?.model_f?.[row.expiry];
                const atmIv = gexItem?.iv_skew?.atm_iv ?? gexItem?.summary?.atm_iv;
                return (
                  <tr key={row.expiry}>
                    <td><button type="button" className="c335-text-link" id={`cme-contract-${row.expiry}`}
                      onClick={() => onNavigateTab("chain", "", row.expiry)}>{formatCMEExpiryLabel(row.expiry)} →</button></td>
                    <td><span data-option-side={row.putOi !== null ? "PUT" : undefined}>{formatNumber(row.putOi)}</span> / {fmtSigned(row.putDelta)}</td>
                    <td><span data-option-side={row.callOi !== null ? "CALL" : undefined}>{formatNumber(row.callOi)}</span> / {fmtSigned(row.callDelta)}</td>
                    <td>{formatNumber(row.totalOi)} / {fmtSigned(row.totalDelta)}</td>
                    <td>{fmtPctRatio(row.putOi, row.callOi)}</td>
                    <td>{formatPrice(fVal, 2)}</td>
                    <td>{formatCompactNumber(gexItem?.summary?.net_gex, "", 2)}</td>
                    <td>{typeof atmIv === "number" && Number.isFinite(atmIv) ? `${(atmIv > 1 ? atmIv : atmIv * 100).toFixed(2)}%` : "—"}</td>
                  </tr>
                );
              })}
              {visibleContractRows.length === 0 && (
                <tr>
                  <td colSpan={8} className="c335-empty-cell">当前交易日暂无分到期月对比明细。</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="ws-panel">
        <div className="ws-panel-head">
          <h2>近远月持仓变化</h2>
          <span className="ws-panel-sub">近月减仓与远月增仓只能提示可能移仓，无法识别同一交易方</span>
        </div>
        {hiddenRollCount > 0 && <span className="fa-label">已过滤 {hiddenRollCount} 组远月</span>}
        {rollItems.length > 0 ? (
          <div className="v338-clean-list">
            {rollItems.map((item, idx) => (
              <div key={`${item.near_expiry}-${item.far_expiry}-${idx}`} className="v338-clean-row">
                <strong>
                  {formatCMEExpiryLabel(item.near_expiry)} 与 {formatCMEExpiryLabel(item.far_expiry)}
                </strong>
                <p>
                  近月 ΔOI {fmtSigned(item.near_oi_delta)} · 远月 ΔOI {fmtSigned(item.far_oi_delta)}（远月看跌 {fmtSigned(item.far_put_delta)} / 看涨 {fmtSigned(item.far_call_delta)}）
                  {item.labels?.length ? ` · ${item.labels.map(translateDecisionText).join(" / ")}` : ""}
                </p>
              </div>
            ))}
          </div>
        ) : snapRolls.length > 0 ? (
          <div className="v338-clean-list">
            {snapRolls.map((sig, idx) => (
              <div key={idx} className="v338-clean-row">
                <strong>{formatCMEExpiryLabel(sig.near_expiry)} → {formatCMEExpiryLabel(sig.far_expiry)}</strong>
                <p>{sig.evidence?.map(translateDecisionText).join("；") || "检测到跨月结构变化"}</p>
              </div>
            ))}
          </div>
        ) : (
          <p className="q-note">{decision?.roll_summary?.reason ? translateDecisionText(decision.roll_summary.reason) : "本版没有可比较的跨月持仓记录。"}</p>
        )}
      </section>
    </div>
  );
}

/* ── 3. 全链明细 (chain) ──────────────────────────────────────────────────── */
function ExpiryFilter({ snapshot, decision, selectedExpiry, onSelectExpiry, months, label = "全部月份" }:
  Pick<CMEV338SharedProps, "snapshot" | "decision" | "selectedExpiry" | "onSelectExpiry"> & { months?: string[]; label?: string }) {
  const expiries = months ?? resolveCMEActiveExpiryScope(snapshot, decision).allExpiries;
  return <label>到期月
    <select className="c335-input" aria-label="筛选到期月" value={selectedExpiry ?? ""}
      onChange={event => onSelectExpiry(event.target.value || undefined)}>
      <option value="">{label}</option>
      {selectedExpiry && !expiries.includes(selectedExpiry) && <option value={selectedExpiry}>{selectedExpiry}（未覆盖）</option>}
      {expiries.map(exp => <option value={exp} key={exp}>{exp}</option>)}
    </select>
  </label>;
}

export function CMEV338ChainTab({
  snapshot,
  decision,
  selectedExpiry,
  onSelectExpiry,
  windowUsd = 500,
  onWindowChange,
  strikeQuery = "",
  onStrikeQueryChange,
}: CMEV338SharedProps) {
  const [side, setSide] = useState<"ALL" | "CALL" | "PUT">("ALL");
  const [sortKey, setSortKey] = useState<"strike" | "oi" | "delta" | "volume" | "score" | "gex">("strike");
  const [page, setPage] = useState(0);
  const pageSize = 25;

  const anchor = resolveAnchorPrice(snapshot, decision, selectedExpiry);
  const windowCenter = useMemo(
    () => resolveWindowCenter(anchor.price, decision),
    [anchor.price, decision],
  );
  const baseRows = useMemo(
    () => buildUnifiedStrikeRows(snapshot, decision, selectedExpiry),
    [snapshot, decision, selectedExpiry],
  );

  useEffect(() => {
    setPage(0);
  }, [snapshot.trade_date, selectedExpiry]);

  const parsedStrikeQuery = strikeQuery.trim() ? Number(strikeQuery.trim()) : null;
  const invalidStrike = parsedStrikeQuery !== null && (!Number.isSafeInteger(parsedStrikeQuery) || parsedStrikeQuery <= 0);
  const queryBounds = useMemo(() => {
    if (parsedStrikeQuery !== null) {
      return { strikeMin: parsedStrikeQuery, strikeMax: parsedStrikeQuery };
    }
    if (windowUsd > 0 && windowCenter.center !== null) {
      return {
        strikeMin: Math.ceil(windowCenter.center - windowUsd),
        strikeMax: Math.floor(windowCenter.center + windowUsd),
      };
    }
    return { strikeMin: undefined, strikeMax: undefined };
  }, [parsedStrikeQuery, windowUsd, windowCenter.center]);

  const tradeDate = /^\d{4}-\d{2}-\d{2}$/.test(snapshot.trade_date) ? snapshot.trade_date : undefined;
  const chainEnabled = Boolean(snapshot.has_data && tradeDate && !invalidStrike);
  const sortSpec: { sort_by: CMEOptionsChainSortBy; sort_dir: "asc" | "desc" } = (
    {
      strike: { sort_by: "strike", sort_dir: "asc" },
      oi: { sort_by: "total_oi", sort_dir: "desc" },
      delta: { sort_by: "delta_oi", sort_dir: "desc" },
      volume: { sort_by: "volume", sort_dir: "desc" },
      score: { sort_by: "wall_score", sort_dir: "desc" },
      gex: { sort_by: "gex", sort_dir: "desc" },
    } as const
  )[sortKey];

  const { chainData: chain, chainLoading } = useCMEOptionsChain(
    {
      date: tradeDate,
      expiry: selectedExpiry || undefined,
      side,
      strike_min: queryBounds.strikeMin,
      strike_max: queryBounds.strikeMax,
      sort_by: sortSpec.sort_by,
      sort_dir: sortSpec.sort_dir,
      page: page + 1,
      limit: pageSize,
      includeObservationFallback: snapshot.observation_only === true ? true : undefined,
    },
    chainEnabled,
    snapshot.snapshot_id,
  );

  const filtered = useMemo(() => {
    if (invalidStrike) return [];
    const qStrike = parsedStrikeQuery;
    return baseRows
      .filter((r) => {
        if (qStrike === null && windowUsd && windowCenter.center !== null && Math.abs(r.strike - windowCenter.center) > windowUsd) return false;
        if (side === "CALL" && r.dominantSide && !r.dominantSide.toUpperCase().includes("CALL") && (r.callOi ?? 0) <= 0) return false;
        if (side === "PUT" && r.dominantSide && !r.dominantSide.toUpperCase().includes("PUT") && (r.putOi ?? 0) <= 0) return false;
        if (qStrike !== null && Number.isFinite(qStrike) && r.strike !== qStrike) return false;
        return true;
      })
      .sort((a, b) => {
        if (sortKey === "oi") return (b.totalOi ?? -1) - (a.totalOi ?? -1);
        if (sortKey === "delta") return Math.abs(b.deltaOi ?? 0) - Math.abs(a.deltaOi ?? 0);
        if (sortKey === "volume") return (b.volume ?? -1) - (a.volume ?? -1);
        if (sortKey === "score") return (b.wallScore ?? -1) - (a.wallScore ?? -1);
        return a.strike - b.strike;
      });
  }, [baseRows, windowUsd, windowCenter.center, side, parsedStrikeQuery, invalidStrike, sortKey]);

  const revision = chainRevision(snapshot, chain?.snapshot_id);
  const chainData = chain && revision !== "mismatch" && chain.trade_date === tradeDate
    && chain.record_kind === (snapshot.observation_only ? "observation" : "research")
    ? chain : null;
  const usingLiveChain = chainData !== null;
  const chainMonths = chainData?.selected_expiries;
  const pending = !usingLiveChain && chainLoading;
  const liveRows = useMemo(() => chainData?.items.map(chainRow) ?? [], [chainData]);

  const totalCount = usingLiveChain ? chainData.total_rows : filtered.length;
  const pageCount = Math.max(1, Math.ceil(totalCount / pageSize));
  const safePage = Math.min(page, pageCount - 1);
  const display = pending ? [] : usingLiveChain
    ? liveRows
    : filtered.slice(safePage * pageSize, (safePage + 1) * pageSize).map((row) => ({
        ...row,
        callIv: null as number | null,
        putIv: null as number | null,
        gex: null as number | null,
      }));

  const fmtIvPct = (value: number | null | undefined): string => {
    if (typeof value !== "number" || !Number.isFinite(value)) return "—";
    const pct = value * 100;
    return `${pct.toFixed(1)}%`;
  };

  const exportCsv = () => {
    const header = "expiry,strike,call_oi,put_oi,total_oi,delta_oi,volume,pnt,call_iv,put_iv,gex,wall_score,dominant_side";
    const sourceRows = usingLiveChain
      ? liveRows
      : filtered.map((r) => ({ ...r, callIv: null, putIv: null, gex: null }));
    const lines = sourceRows.map((r) =>
      [
        r.expiry,
        r.strike,
        r.callOi ?? "",
        r.putOi ?? "",
        r.totalOi ?? "",
        r.deltaOi ?? "",
        r.volume ?? "",
        r.pnt ?? "",
        r.callIv ?? "",
        r.putIv ?? "",
        r.gex ?? "",
        r.wallScore ?? "",
        r.dominantSide ?? "",
      ].join(","),
    );
    const blob = new Blob([`\ufeff${header}\n${lines.join("\n")}`], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `cme-options-chain-${snapshot.trade_date || "latest"}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="c335-view">
      <section className="ws-panel cme-chain">
        <div className="ws-panel-head">
          <h2>{usingLiveChain || pending ? (snapshot.observation_only ? "观测明细" : "全链明细") : "快照重点档位"}</h2>
          {!pending && <span className="ws-panel-sub">{formatNumber(totalCount)} 条 · 第 {safePage + 1}/{pageCount} 页</span>}
        </div>
        {usingLiveChain ? <div className="cme-chain-meta">
          <span>全链 OI {formatNumber(chainData.total_chain_oi)} 张
            {chainData.expiry_summaries.length > 0 && ` · ${chainData.expiry_summaries.length} 个到期月`}
          </span>
          <span>筛选内 {formatNumber(chainData.window_oi)} 张{chainData.window_oi_share !== null && ` · 占全链 ${(chainData.window_oi_share * 100).toFixed(1)}%`}</span>
          <span>{chainScopeLabel(revision === "aligned", chainData.strike_band)}</span>
          {chainLoading && <span role="status">正在更新…</span>}
        </div> : !pending && <p className="cme-caution" role="status">
          {invalidStrike ? "行权价须为正整数，请修改或清除筛选。" : chain ? "明细与所选日期、记录类型或修订版不符，仅列快照重点档位。" : "全链暂不可用，仅列快照重点档位。"}
        </p>}
        <div className="b-toolbar c335-toolbar">
          <ExpiryFilter {...{ snapshot, decision, selectedExpiry, onSelectExpiry }} months={chainMonths}
            label={chainMonths?.length ? `主力 ${chainMonths.length} 个到期月` : undefined} />
          <label>
            <span>距基准</span>
            <select className="c335-input" disabled={!!strikeQuery || windowCenter.center === null}
              value={strikeQuery ? "exact" : windowCenter.center === null ? 0 : windowUsd}
              onChange={(e) => { onWindowChange(Number(e.target.value)); setPage(0); }}>
              {strikeQuery && <option value="exact">指定行权价</option>}
              <option value={0}>全部档位</option>
              <option value={100}>±100 USD</option>
              <option value={200}>±200 USD</option>
              <option value={500}>±500 USD</option>
            </select>
          </label>
          <label>
            <span>方向</span>
            <select className="c335-input" value={side} onChange={(e) => { setSide(e.target.value as "ALL" | "CALL" | "PUT"); setPage(0); }}>
              <option value="ALL">看涨 + 看跌</option>
              <option value="CALL">仅看涨</option>
              <option value="PUT">仅看跌</option>
            </select>
          </label>
          <label>
            <span>排序</span>
            <select className="c335-input" value={sortKey} onChange={(e) => { setSortKey(e.target.value as typeof sortKey); setPage(0); }}>
              <option value="strike">行权价</option>
              <option value="oi">总 OI</option>
              <option value="delta">|ΔOI|</option>
              <option value="volume">成交量</option>
              <option value="score">WallScore</option>
              <option value="gex">Net GEX</option>
            </select>
          </label>
          <label>
            <span>行权价</span>
            <input
              type="number"
              step={1}
              min={1}
              aria-invalid={invalidStrike}
              className="c335-input c335-num"
              placeholder="全部"
              value={strikeQuery}
              onChange={(e) => { onStrikeQueryChange?.(e.target.value); setPage(0); }}
            />
          </label>
          {strikeQuery && (
            <button type="button" className="c335-btn" onClick={() => { onStrikeQueryChange?.(""); setPage(0); }}>清除行权价</button>
          )}
          <button type="button" className="c335-btn" onClick={exportCsv} disabled={display.length === 0}>
            {usingLiveChain ? "导出当前页 CSV" : "导出当前 CSV"}
          </button>
        </div>

        <div className="c335-table-wrap">
          <table className="c335-table">
            <thead>
              <tr>
                <th>行权价 K</th>
                <th>到期月</th>
                <th>持仓较多</th>
                <OiHeaders />
                <th>{usingLiveChain ? "公告" : "研究"} ΔOI</th>
                <th>成交量</th>
                <th>PNT</th>
                <th>IV (<span data-option-side="CALL">C</span> / <span data-option-side="PUT">P</span>)</th>
                <th>GEX</th>
                <th>WallScore</th>
              </tr>
            </thead>
            <tbody>
              {display.map((row) => (
                <tr key={row.key}>
                  <td className="c335-num-strong">{formatPrice(row.strike, 0)}</td>
                  <td title={formatCMEExpiryLabel(row.expiry)}>{row.expiry}</td>
                  <td><OptionSideLabel value={row.dominantSide} /></td>
                  <OiCells row={row} />
                  <td className={row.deltaOi && row.deltaOi > 0 ? "c335-pos" : row.deltaOi && row.deltaOi < 0 ? "c335-neg" : ""}>
                    {fmtSigned(row.deltaOi)}
                  </td>
                  <td>{formatNumber(row.volume)}</td>
                  <td>{formatNumber(row.pnt)}</td>
                  <td>{row.callIv !== null || row.putIv !== null ? `${fmtIvPct(row.callIv)} / ${fmtIvPct(row.putIv)}` : "—"}</td>
                  <td>{formatCompactNumber(row.gex, "", 2, true)}</td>
                  <td>{typeof row.wallScore === "number" ? row.wallScore.toFixed(2) : "—"}</td>
                </tr>
              ))}
              {display.length === 0 && (
                <tr>
                  <td colSpan={12} className="c335-empty-cell">
                    {pending ? <span role="status">正在读取全链明细…</span> : selectedExpiry ? `${formatCMEExpiryLabel(selectedExpiry)}无符合筛选条件的行权价记录。` : "无符合当前筛选条件的行权价记录。"}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {!pending && pageCount > 1 && <div className="c335-pager">
          <button type="button" className="c335-btn" disabled={safePage === 0} onClick={() => setPage((p) => Math.max(0, p - 1))}>
            上一页
          </button>
          <span>{safePage + 1} / {pageCount}</span>
          <button type="button" className="c335-btn" disabled={safePage >= pageCount - 1} onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}>
            下一页
          </button>
        </div>}
      </section>
    </div>
  );
}

export { CMEV338SmileTab } from "./CMEV338SmileTab";

/* ── 5. 波幅与期限 (volatility) ───────────────────────────────────────────── */
export function CMEV338VolatilityTab({ snapshot, decision, selectedExpiry, onSelectExpiry }: CMEV338SharedProps) {
  const [volDays, setVolDays] = useState<number>(7);
  const { allByExpiry, activeByExpiry, hiddenCount, showAllExpiries, setShowAllExpiries, byExpiry } = useCMEModelExpiries(snapshot, decision);
  const targetEntry = selectedExpiry ? allByExpiry.find(([exp]) => exp === selectedExpiry) : activeByExpiry[0];
  const rawIv = targetEntry?.[1]?.iv_skew?.atm_iv ?? targetEntry?.[1]?.summary?.atm_iv ?? null;
  const atmIvPct = ivPoints(rawIv);
  const fAnchor = targetEntry?.[1]?.summary?.forward_price ?? targetEntry?.[1]?.summary?.f_value ?? null;
  const remDays = typeof targetEntry?.[1]?.summary?.time_to_expiry === "number" ? targetEntry[1].summary.time_to_expiry * 365 : null;
  const effDays = remDays !== null && remDays > 0 ? Math.min(remDays, volDays) : null;
  const move1Sigma = fAnchor !== null && fAnchor > 0 && rawIv !== null && rawIv > 0 && effDays !== null
    ? fAnchor * rawIv * Math.sqrt(effDays / 365) : null;
  const netGex = snapshot.gex?.netgex_aggregate?.net_gex ?? null;

  return (
    <div className="c335-view">
      <section className="ws-take">
        <div className="ws-kicker">平值隐波与波动范围</div>
        <p>{move1Sigma !== null && effDays !== null
          ? `按 ${targetEntry?.[0]} 本期平值隐波试算，${formatNumber(effDays, 1)} 天的一倍标准差约为每盎司 ${formatPrice(move1Sigma, 1)} 美元。它只描述波动幅度，无法判断上涨还是下跌。`
          : "所选到期月缺少有效的期货基准、平值隐波或剩余期限，暂不试算波动范围。"}</p>
      </section>

      <div className="ws-metrics">
        <div>
          <span>ATM IV</span>
          <strong>{atmIvPct !== null ? `${atmIvPct.toFixed(2)}%` : "—"}</strong>
          <small>{targetEntry ? formatCMEExpiryLabel(targetEntry[0]) : selectedExpiry ? `${selectedExpiry} 未覆盖` : "模型未就绪"}</small>
        </div>
        <div>
          <span>到期剩余</span>
          <strong>{remDays !== null ? `${remDays.toFixed(1)} 天` : "—"}</strong>
          <small>公告模型时点</small>
        </div>
        <div>
          <span>理论波幅 ±</span>
          <strong>{move1Sigma !== null ? formatPrice(move1Sigma, 1) : "—"}</strong>
          <small>美元/盎司{effDays !== null && ` · ${formatNumber(effDays, 1)} 日`}</small>
        </div>
        <div>
          <span>合并 GEX 研究代理</span>
          <strong>{formatCompactNumber(netGex, "", 2)}</strong>
          <small>USD / 标的 1% 变化</small>
        </div>
      </div>

      <div className="c335-grid-2">
        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>波动区间试算 · GC 期货基准</h2>
          </div>
          <div className="b-toolbar c335-toolbar">
            <ExpiryFilter {...{ snapshot, decision, selectedExpiry, onSelectExpiry }} months={byExpiry.map(([exp]) => exp)} label="近月" />
            <label>
              <span>日历天数</span>
              <select className="c335-input" value={volDays} onChange={(e) => setVolDays(Number(e.target.value))}>
                {[1, 3, 7, 14, 30].map((d) => (
                  <option key={d} value={d}>{d} 日</option>
                ))}
              </select>
            </label>
          </div>
          <div className="ws-metrics ws-metrics--compact">
            <div>
              <span>下沿</span>
              <strong>{fAnchor !== null && move1Sigma !== null ? formatPrice(fAnchor - move1Sigma, 1) : "—"}</strong>
              <small>理论 −1σ</small>
            </div>
            <div>
              <span>期货基准</span>
              <strong>{formatPrice(fAnchor, 1)}</strong>
              <small>{targetEntry ? formatCMEExpiryLabel(targetEntry[0]) : "GC 基准"}</small>
            </div>
            <div>
              <span>上沿</span>
              <strong>{fAnchor !== null && move1Sigma !== null ? formatPrice(fAnchor + move1Sigma, 1) : "—"}</strong>
              <small>理论 +1σ</small>
            </div>
          </div>
          <p className="q-note">按 F × 平值隐波 × √(天数 / 365) 估算，最多算至到期日。上下沿不能用作支撑或阻力。</p>
        </section>

        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>各到期月期限与理论波幅</h2>
            {hiddenCount > 0 && (
              <div className="c335-panel-actions">
                <span className="ws-panel-sub">
                  {showAllExpiries
                    ? `全部 ${allByExpiry.length} 月`
                    : `主力 ${activeByExpiry.length} 月`}
                </span>
                <button
                  type="button"
                  className="c335-btn c335-btn--sm"
                  onClick={() => setShowAllExpiries((v) => !v)}
                >
                  {showAllExpiries ? "仅看主力月" : `展开全部远月 (${allByExpiry.length})`}
                </button>
              </div>
            )}
          </div>
          <div className="c335-table-wrap">
            <table className="c335-table">
              <thead>
                <tr>
                  <th>期权月</th>
                  <th>基准 F</th>
                  <th>剩余天数</th>
                  <th>ATM IV</th>
                  <th>到期理论 ±USD</th>
                </tr>
              </thead>
              <tbody>
                {byExpiry.map(([exp, item]) => {
                  const f = item.summary?.forward_price ?? item.summary?.f_value ?? null;
                  const ivRaw = item.iv_skew?.atm_iv ?? item.summary?.atm_iv ?? null;
                  const iv = ivPoints(ivRaw);
                  const d = typeof item.summary?.time_to_expiry === "number" ? item.summary.time_to_expiry * 365 : null;
                  const m = f !== null && f > 0 && ivRaw !== null && ivRaw > 0 && d !== null && d > 0
                    ? f * ivRaw * Math.sqrt(d / 365) : null;
                  return (
                    <tr key={exp}>
                      <td className="c335-num-strong">{formatCMEExpiryLabel(exp)}</td>
                      <td>{formatPrice(f, 1)}</td>
                      <td>{d !== null ? `${d.toFixed(1)} 日` : "—"}</td>
                      <td>{iv !== null ? `${iv.toFixed(2)}%` : "—"}</td>
                      <td>{m !== null ? `±${formatPrice(m, 1)}` : "—"}</td>
                    </tr>
                  );
                })}
                {byExpiry.length === 0 && (
                  <tr>
                    <td colSpan={5} className="c335-empty-cell">当前交易日暂无期限波动率参数。</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}

/* ── 6. Greeks / GEX (gex) ────────────────────────────────────────────────── */
export function CMEV338GexTab({ snapshot, decision }: CMEV338SharedProps) {
  const { allByExpiry, activeByExpiry, hiddenCount, showAllExpiries, setShowAllExpiries, byExpiry } = useCMEModelExpiries(snapshot, decision);
  const { netGex, gammaDecision, gammaZero, gamma } = aggregateGamma(snapshot, decision);
  const regime = translateGammaRegime(gamma?.regime);
  const flipBand = gamma?.flip_band;
  const exposures = byExpiry.map(([expiry, item]) => ({
    expiry, f: item.summary?.forward_price, zero: item.summary?.gamma_zero, call: item.summary?.call_gex_signed,
    put: item.summary?.put_gex_signed, net: item.summary?.net_gex, gross: item.summary?.total_gex,
    dex: snapshot.exposure?.[expiry]?.net_delta_exposure, vega: snapshot.exposure?.[expiry]?.total_vega,
    theta: snapshot.exposure?.[expiry]?.total_theta,
  }));

  return (
    <div className="c335-view">
      <div className="ws-metrics">
        <div>
          <span>合并净 GEX</span>
          <strong className={netGex !== null && netGex < 0 ? "c335-neg" : netGex !== null && netGex > 0 ? "c335-pos" : ""}>
            {netGex === null ? "暂缺" : formatCompactNumber(netGex, "", 2)}
          </strong>
          <small>USD / 标的 1% 变化</small>
        </div>
        <div>
          <span>盘中 Gamma 机制</span>
          <strong>{regime}</strong>
          <small>{netGex === null ? "到期月数据不完整" : gamma?.regime === "unavailable" || !gamma
            ? "仅有报告日估值，盘中条件未就绪" : "依据盘中 GC 等价价与 Gamma Zero"}</small>
        </div>
        <div>
          <span>Gamma Zero</span>
          <strong>{formatPrice(gammaZero, 1)}</strong>
          <small>GC 期货坐标变号参考</small>
        </div>
        <div>
          <span>翻转区间</span>
          <strong>{flipBand ? `${formatPrice(flipBand.lower, 0)}–${formatPrice(flipBand.upper, 0)}` : "—"}</strong>
          <small>{flipBand ? `步长 ${flipBand.step} USD` : "待模型翻转带"}</small>
        </div>
      </div>

      <CMEAggregateChanges snapshot={snapshot} decision={gammaDecision} />
      <CMEExpiryChanges snapshot={snapshot} decision={gammaDecision} metric="gex" />
      <div className="cme-chart-pair">
        {gammaDecision ? <GammaProfileChart decision={gammaDecision} /> :
          <p className="ws-panel">跨月 GEX 曲线暂不可用。</p>}
        <div className="cme-greeks">
          <section className="ws-panel">
            <div className="ws-panel-head">
              <h2>各到期月 Greeks / 敞口汇总</h2>
              {hiddenCount > 0 && (
                <div className="c335-panel-actions">
                  <span className="ws-panel-sub">
                    {showAllExpiries
                      ? `全部 ${allByExpiry.length} 月`
                      : `主力 ${activeByExpiry.length} 月`}
                  </span>
                  <button
                    type="button"
                    className="c335-btn c335-btn--sm"
                    onClick={() => setShowAllExpiries((v) => !v)}
                  >
                    {showAllExpiries ? "仅看主力月" : `展开全部远月 (${allByExpiry.length})`}
                  </button>
                </div>
              )}
            </div>
            <div className="c335-table-wrap">
              <table className="c335-table" aria-label="分月模型敞口">
                <thead><tr>
                  <th>指标</th>
                  {exposures.map(({ expiry }) => <th key={expiry} title={formatCMEExpiryLabel(expiry)}>{expiry}</th>)}
                </tr></thead>
                <tbody>
                  {exposures.length ? ([
                    ["f", "GC 期货基准"], ["zero", "Gamma 零点"],
                    ["call", "看涨 GEX", "CALL"], ["put", "看跌 GEX", "PUT"],
                    ["net", "净 GEX"], ["gross", "总 GEX"], ["dex", "净 DEX"],
                    ["vega", "Vega / 1 个波动率点"], ["theta", "Theta / 日"],
                  ] as const).map(([key, label, side]) => (
                    <tr key={key}>
                      <td data-option-side={side}>{label}</td>
                      {exposures.map(row => <td key={row.expiry} data-option-side={side} title={formatNumber(row[key], 2)}>
                        {key === "f" || key === "zero" ? formatPrice(row[key], 1)
                          : formatCompactNumber(row[key], "", 2, key !== "gross")}
                      </td>)}
                    </tr>
                  )) : <tr><td className="c335-empty-cell">当前交易日暂无分月敞口。</td></tr>}
                </tbody>
              </table>
            </div>
            <p className="q-note">价格单位为美元/盎司，敞口单位为美元。GEX 和 DEX 采用研究区间，Vega 和 Theta 采用该月收录范围。GEX 按 GC 变动 1% 估算，看涨取正、看跌取负。公开持仓不能确认做市商头寸。</p>
          </section>
        </div>
      </div>
    </div>
  );
}

/* ── 7. 资金行为 (flow) ───────────────────────────────────────────────────── */
export function CMEV338FlowTab({ snapshot, decision, onNavigateTab }: CMEV338SharedProps) {
  const intent = decision?.intent_summary;
  const primary = intent?.type ? intent : snapshot.intent;
  const matched = cmeIntent(primary?.type);
  const scores = new Map(CME_INTENTS.map(item => [item.id, intent?.scores?.[item.type] ?? intent?.scores?.[item.id]]));
  const pnt = decision?.pnt_summary;
  const groups = [
    { label: pnt?.legacy ? "历史入选档位" : "协议成交活跃档位", rows: pnt?.top_activity ?? [] },
    { label: "仅有大宗成交证据，不参与 PNT 排名", rows: pnt?.block_only_activity ?? [] },
  ].filter(group => group.rows.length);
  const partialPnt = pnt?.legacy || pnt?.status === "partial";
  const evidence = primary?.evidence ?? [];

  return (
    <div className="c335-view">
      <div className="ws-metrics">
        <div>
          <span>首选解释</span>
          <strong>{translateIntent(primary?.type)}</strong>
          <small>需由同合约价格和后续公告验证</small>
        </div>
        <div>
          <span>模型评分</span>
          <strong>{formatNumber(primary?.score ?? (matched && scores.get(matched.id)), 2)}</strong>
          <small>证据匹配程度，未经概率校准</small>
        </div>
        <div>
          <span>{partialPnt ? "已观测 PNT 小计" : "协议成交 PNT"}（张）</span>
          <strong>{formatNumber(pnt?.pnt_totals?.total)}</strong>
          <small>
            <bdi data-option-side="CALL">看涨 {formatNumber(pnt?.pnt_totals?.call)}</bdi>
            {" / "}
            <bdi data-option-side="PUT">看跌 {formatNumber(pnt?.pnt_totals?.put)}</bdi>
          </small>
        </div>
        <div>
          <span>大宗 Block 子集（张）</span>
          <strong>{formatNumber(pnt?.block_totals?.total)}</strong>
          <small>{pnt?.block_coverage_status === "partial" ? "已观测小计，覆盖不完整"
            : pnt?.block_coverage_status === "observed" ? "已包含在协议成交中" : "大宗成交覆盖待核验"}</small>
        </div>
      </div>
      <section className="ws-panel cme-intents">
        <div className="ws-panel-head">
          <h2>资金行为假设</h2>
          <span className="ws-panel-sub">公开持仓无法确认交易方和买卖方向</span>
        </div>
        {!!evidence.length && <p className="fa-body-text">本版依据 · {evidence.map(translateDecisionText).join(" · ")}</p>}
        {matched || intent && Object.keys(intent.scores).length ? (
          <table className="c335-table">
            <thead><tr><th>解释</th><th>评分</th><th>下一步验证</th><th>证据</th></tr></thead>
            <tbody>{CME_INTENTS.map(item => {
              const selected = item === matched;
              const score = selected ? primary?.score ?? scores.get(item.id) : scores.get(item.id);
              return <tr key={item.id} aria-current={selected || undefined}>
                <th scope="row">{item.id} · {item.name}{selected && " · 首选"}</th>
                <td>{formatNumber(score, 2)}</td>
                <td>{item.verify}</td>
                <td><button type="button" className="c335-text-link" onClick={() => onNavigateTab(item.route)}>
                  查看{item.name}证据 →
                </button></td>
              </tr>;
            })}</tbody>
          </table>
        ) : <p className="q-note">本版没有可对照的资金行为评分。</p>}
      </section>

      <div className="c335-grid-2">
        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>协议成交与大宗子集</h2>
            <span className="ws-panel-sub">PNT 已包含 Block</span>
          </div>
          {pnt?.legacy && groups.length > 0 && <p className="q-note">旧版按重叠成交量入选，保留原顺序和历史评分，不作新排名。</p>}
          {groups.length > 0 ? (
            <div className="c335-table-wrap">
              <table className="c335-table">
                <thead>
                  <tr>
                    <th>到期月</th>
                    <th>行权价</th>
                    <th>方向</th>
                    <th>PNT</th>
                    <th>Block</th>
                    <th>ΔOI</th>
                  </tr>
                </thead>
                {groups.map(group => <tbody key={group.label}>
                  <tr><th className="cme-flow-group" colSpan={6}>{group.label}</th></tr>
                  {group.rows.map((row, idx) => (
                    <tr key={idx}>
                      <td>{formatCMEExpiryLabel(row.expiry)}</td>
                      <td className="c335-num-strong">{formatPrice(row.strike, 0)}</td>
                      <td><OptionSideLabel value={row.side} /></td>
                      <td>{formatNumber(row.pnt)}</td>
                      <td>{formatNumber(row.block)}</td>
                      <td>{fmtSigned(row.delta)}</td>
                    </tr>
                  ))}
                </tbody>)}
              </table>
            </div>
          ) : (
            <p className="q-note">本版没有入选的协议成交档位。</p>
          )}
        </section>

        <div className="ws-panel c335-chart-embed">
          {decision ? (
            <DeltaOiChart decision={decision} />
          ) : (
            <p className="q-note">ΔOI 动能分布待决策模型返回后展示。</p>
          )}
        </div>
      </div>
    </div>
  );
}

/* ── 8. 动态墙位 (walls) ──────────────────────────────────────────────────── */
export function CMEV338WallsTab({
  snapshot, decision, selectedExpiry, onSelectExpiry, onNavigateTab, windowUsd, onWindowChange,
}: CMEV338SharedProps) {
  const anchor = resolveAnchorPrice(snapshot, decision, selectedExpiry);
  const wallRows = useMemo(() => (snapshot.wall_scores ?? [])
    .filter(w => !selectedExpiry || w.expiry === selectedExpiry)
    .flatMap(w => w.strike === null ? [] : [{ ...w, strike: w.strike }])
    .filter(w => !windowUsd || anchor.price === null || Math.abs(w.strike - anchor.price) <= windowUsd)
    .sort((a, b) => compareNullableNumbers(a.wall_score, b.wall_score, "desc")),
    [snapshot.wall_scores, selectedExpiry, windowUsd, anchor.price]);

  const resistance = anchor.price !== null ? wallRows.filter((w) => w.strike > anchor.price!).slice(0, 3) : [];
  const support = anchor.price !== null ? wallRows.filter((w) => w.strike < anchor.price!).slice(0, 3) : [];
  const mapRows = [...support, ...resistance].sort((a, b) => a.strike - b.strike);

  return (
    <div className="c335-view">
      <div className="ws-metrics">
        <div>
          <span>GC 期货基准</span>
          <strong>{formatPrice(anchor.price, 2)}</strong>
          <small>{anchor.label}</small>
        </div>
        <div>
          <span>候选墙位数</span>
          <strong>{wallRows.length}</strong>
          <small>{windowUsd && anchor.price !== null ? `±${windowUsd} USD 窗口` : "全部档位"}</small>
        </div>
        <div>
          <span>上方关注</span>
          <strong>{resistance[0] ? formatPrice(resistance[0].strike, 0) : "—"}</strong>
          <small>{resistance[0] ? `评分 ${formatNumber(resistance[0].wall_score, 2)}` : "暂无上方墙位"}</small>
        </div>
        <div>
          <span>下方关注</span>
          <strong>{support[0] ? formatPrice(support[0].strike, 0) : "—"}</strong>
          <small>{support[0] ? `评分 ${formatNumber(support[0].wall_score, 2)}` : "暂无下方墙位"}</small>
        </div>
      </div>

      <div className={decision ? "cme-chart-pair cme-wall-pair" : ""}>
        {decision && <KeyLevelsChart decision={decision} />}
        <section className="ws-panel cme-wall-table">
          <div className="ws-panel-head">
            <h2>候选墙位</h2><span className="ws-panel-sub">按评分各取前三 · 点击行权价查明细</span>
          </div>
          <div className="b-toolbar c335-toolbar">
            <ExpiryFilter {...{ snapshot, decision, selectedExpiry, onSelectExpiry }} />
            <label>
              <span>距锚点</span>
              <select className="c335-input" disabled={anchor.price === null} value={anchor.price === null ? 0 : windowUsd}
                onChange={(e) => onWindowChange(Number(e.target.value))}>
                <option value={100}>±100 USD</option>
                <option value={200}>±200 USD</option>
                <option value={500}>±500 USD</option>
                <option value={0}>全部档位</option>
              </select>
            </label>
            <button type="button" className="c335-btn" onClick={() => onNavigateTab("levels")}>关键位复核 →</button>
            <button type="button" className="c335-btn" onClick={() => onNavigateTab("basis")}>期现基差 →</button>
          </div>
          <div className="c335-table-wrap">
            <table className="c335-table">
              <thead>
                <tr>
                  <th>方向</th>
                  <th>期权月</th><th>GC 行权价</th>
                  <th>评分</th>
                  <th>类型</th>
                  <th>持仓 OI</th>
                  <th>公告 ΔOI</th>
                  <th>PNT</th>
                  <th>距锚点</th>
                </tr>
              </thead>
              <tbody>
                {(mapRows.length > 0 ? mapRows : wallRows.slice(0, 8)).map((row) => (
                  <tr key={`${row.expiry}-${row.strike}-${row.wall_type}`}>
                    <td>{anchor.price !== null ? (row.strike > anchor.price ? "上方" : row.strike < anchor.price ? "下方" : "基准") : "库存候选"}</td>
                    <td>{row.expiry ?? "—"}</td>
                    <td><button type="button" className="c335-text-link" id={`wall-${row.expiry}-${row.strike}`}
                      aria-label={`查 ${row.expiry ?? "各月"} ${row.strike} 逐档明细`}
                      onClick={() => onNavigateTab("chain", String(row.strike), row.expiry)}>{formatPrice(row.strike, 0)} →</button></td>
                    <td>{formatNumber(row.wall_score, 2)}</td>
                    <td data-option-side={row.wall_type === "Call Wall" ? "CALL" : row.wall_type === "Put Wall" ? "PUT" : undefined}>{wallTypeLabel(row.wall_type)}</td>
                    <td>{formatNumber(row.oi)}</td>
                    <td className={row.delta_oi && row.delta_oi > 0 ? "c335-pos" : row.delta_oi && row.delta_oi < 0 ? "c335-neg" : ""}>
                      {fmtSigned(row.delta_oi)}
                    </td>
                    <td>{row.pnt == null && row.observed_pnt != null
                      ? `已见 ${formatNumber(row.observed_pnt)}` : formatNumber(row.pnt)}</td>
                    <td>{anchor.price !== null ? fmtSigned(row.strike - anchor.price, 1) : "—"}</td>
                  </tr>
                ))}
                {wallRows.length === 0 && (
                  <tr>
                    <td colSpan={9} className="c335-empty-cell">所选到期月和价格范围内暂无墙位评分。</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <CMEWallChanges snapshot={snapshot} decision={decision} expiry={selectedExpiry} anchor={anchor.price} width={windowUsd} />
          <p className="q-note">评分反映关注程度，支撑或阻力仍需同合约价格确认。左图按整份研究展示。</p>
        </section>
      </div>
    </div>
  );
}
