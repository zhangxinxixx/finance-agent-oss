import { Fragment, useState } from "react";
import { useCMEModelExpiries } from "../../hooks/useCMEModelExpiries";
import type { CMEExpiryChange, CMEOptionsIVSkew, CMEOptionsResponse } from "../../types/cme-options";
import { pairedFiniteSegments } from "../charts/AnalysisChart";
import type { CMEV338SharedProps } from "./CMEV338ChainTabs";
import {
  CMEExpiryChanges, changeReasons, phaseName, pointChange, resolveExpiryComparison, snapshotPhase,
} from "./CMEReportReadings";
import { fmtSigned, formatCMEExpiryLabel, formatNumber, ivPoints } from "./cmeOptionsFormat";

const smileMetrics = [
  ["atm", "平值 IV", undefined, "atm_iv_change_pp"],
  ["p25", "25Δ 看跌", "PUT", "put_25d_change_pp"],
  ["c25", "25Δ 看涨", "CALL", "call_25d_change_pp"],
  ["s25", "25Δ 偏斜", undefined, "skew_25d_change_pp"],
  ["p10", "10Δ 看跌", "PUT", "put_10d_change_pp"],
  ["c10", "10Δ 看涨", "CALL", "call_10d_change_pp"],
  ["s10", "10Δ 偏斜", undefined, "skew_10d_change_pp"],
] as const;

function smileLevels(skew: CMEOptionsIVSkew, atm?: number | null) {
  return {
    atm: ivPoints(skew.atm_iv ?? atm),
    p25: ivPoints(skew.put_25d_iv), c25: ivPoints(skew.call_25d_iv), s25: skew.put_25d_iv == null || skew.call_25d_iv == null ? null : ivPoints(skew.skew_25d),
    p10: ivPoints(skew.put_10d_iv), c10: ivPoints(skew.call_10d_iv), s10: skew.put_10d_iv == null || skew.call_10d_iv == null ? null : ivPoints(skew.tail_skew_10d ?? skew.skew_10d),
  };
}

function toSmileRow([exp, item]: [string, CMEOptionsResponse["gex"]["by_expiry"][string]]) {
  const years = item.summary?.time_to_expiry;
  return { exp, days: typeof years === "number" ? years * 365 : null, ...smileLevels(item.iv_skew ?? {}, item.summary?.atm_iv) };
}

type SmileLevels = ReturnType<typeof smileLevels>;

function comparableLevels(focus: SmileLevels, skew: CMEOptionsIVSkew, change?: CMEExpiryChange) {
  const previous = smileLevels(skew);
  for (const [key, , , field] of smileMetrics) {
    if (focus[key] === null || change?.[field] === null) previous[key] = null;
  }
  if (previous.p25 === null || previous.c25 === null) previous.s25 = null;
  if (previous.p10 === null || previous.c10 === null) previous.s10 = null;
  return smileMetrics.some(([key]) => previous[key] !== null) ? previous : null;
}

function smileValue(key: keyof SmileLevels, value: number | null, precise = false) {
  if (value === null) return "—";
  if (key === "s25" || key === "s10") return precise ? fmtSigned(value, 4) : pointChange(value);
  return formatNumber(value, precise ? 4 : 2) + "%";
}

type SmileColumn = {
  label: string;
  levels: SmileLevels;
  change?: CMEExpiryChange;
  previous?: SmileLevels | null;
};

function SmileTable({ columns, byDate }: { columns: SmileColumn[]; byDate: boolean }) {
  const changes = columns.some(col => col.change);
  const groupMonths = changes && !byDate;
  return <>
    <div className="c335-table-wrap">
      <table className="c335-table" aria-label={byDate ? "分月 IV 与偏斜变化" : "本期隐波与偏斜"}>
        <thead>
          <tr>
            <th rowSpan={groupMonths ? 2 : 1}>指标</th>
            {columns.map(col => <Fragment key={col.label}>
              <th colSpan={groupMonths ? 2 : 1}>{col.label}</th>
              {byDate && col.change && <th>变化</th>}
            </Fragment>)}
          </tr>
          {groupMonths && <tr>{columns.map(col => <Fragment key={col.label}><th>本期</th><th>较上期</th></Fragment>)}</tr>}
        </thead>
        <tbody>
          {smileMetrics.map(([key, label, side, field]) => (
            <tr key={key} className={!side ? "cme-iv-key" : undefined}>
              <td data-option-side={side}>{label}</td>
              {columns.map(col => {
                const delta = col.previous?.[key] == null ? null : col.change?.[field] ?? null;
                const move = byDate ? columns[1].change?.[field] : delta;
                const precise = move != null && move !== 0 && Math.abs(move) < 0.01;
                return <Fragment key={col.label}>
                  <td data-option-side={side}>{smileValue(key, col.levels[key], precise)}</td>
                  {(groupMonths || col.change) && <td>{pointChange(delta)}</td>}
                </Fragment>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    <p className="q-note">偏斜 = 看跌 IV − 看涨 IV。{changes
      ? "偏斜和变化均为百分点，变化按未舍入的原值计算。" : "偏斜以百分点计。"}</p>
  </>;
}

function atmReading(current: number | null, prior: number | null, change?: number | null) {
  if (current === null || prior === null) return "";
  if (change === 0) return `平值隐波与上期持平，为 ${formatNumber(current, 2)}%。`;
  if (change == null) return `平值隐波上期为 ${formatNumber(prior, 2)}%，本期为 ${formatNumber(current, 2)}%。`;
  const digits = Math.abs(change) < 0.01 ? 4 : 2;
  return `平值隐波从 ${formatNumber(prior, digits)}% ${change > 0 ? "升" : "降"}至 ${formatNumber(current, digits)}%（${pointChange(change)} 个百分点）。`;
}

function pointGap(points: number) {
  const magnitude = Math.abs(points);
  return `${formatNumber(magnitude, magnitude > 0 && magnitude < 0.01 ? 4 : 2)} 个百分点`;
}

// The API supplies put minus call in decimal IV units. Verbalize its sign, including a recorded tie.
function skewReading(row: SmileLevels, prior: SmileLevels | null, change?: CMEExpiryChange) {
  const { s25, s10 } = row;
  if (s25 === null && s10 === null) return "两侧隐波或偏斜记录不足，无法比较下跌和上涨保护的定价。";
  if (prior && prior.s25 !== null && prior.s10 !== null && prior.s25 > 0 && prior.s10 > 0 &&
      s25 !== null && s10 !== null && s25 > 0 && s10 > 0) {
    const a = change?.skew_25d_change_pp, b = change?.skew_10d_change_pp;
    if (a != null && b != null) {
      if (a < 0 && b < 0) return "下跌保护仍比上涨保护贵，但两个档位的价差都在收窄。";
      if (a > 0 && b > 0) return "下跌保护仍比上涨保护贵，两个档位的价差都在扩大。";
      if (a === 0 && b === 0) return "两个档位的下跌保护溢价均与上期持平。";
    }
    return `下跌保护仍较贵。25Δ 价差从 ${formatNumber(prior.s25, 2)} 变为 ${pointGap(s25)}，10Δ 从 ${formatNumber(prior.s10, 2)} 变为 ${pointGap(s10)}。`;
  }
  if (s25 !== null && s10 !== null && ((s25 > 0 && s10 > 0) || (s25 < 0 && s10 < 0))) {
    const side = s25 > 0 ? "下跌" : "上涨";
    const legs = s25 > 0 ? "看跌隐波比看涨高" : "看涨隐波比看跌高";
    return `${side}保护定价更高。较靠近平值的 25Δ 档，${legs} ${pointGap(s25)}。更远的 10Δ 档，高 ${pointGap(s10)}。`;
  }
  const leg = (label: string, gap: number | null) => {
    if (gap === null) return label + " 档缺少可比读数。";
    if (gap === 0) return label + " 档看涨与看跌隐波持平。";
    return `${label} 档${gap > 0 ? "看跌隐波比看涨高" : "看涨隐波比看跌高"} ${pointGap(gap)}。`;
  };
  return leg("25Δ", s25) + leg("10Δ", s10);
}

function SmileCurve({ lines, expiry }: {
  lines: { name: string; row: SmileLevels }[];
  expiry?: string;
}) {
  const anchors = ["10Δ 看跌", "25Δ 看跌", "ATM", "25Δ 看涨", "10Δ 看涨"];
  const colors = ["var(--chart-gold)", "var(--chart-blue)", "var(--chart-purple)"];
  const smileSeries = lines.map(({ row, name }, i) => ({
    name, color: colors[i], prior: !!expiry && i === 1,
    segments: pairedFiniteSegments([-10, -5, 0, 5, 10], [row.p10, row.p25, row.atm, row.c25, row.c10]),
  })).filter(s => s.segments.length > 0);
  const allY = smileSeries.flatMap(s => s.segments.flat().map(p => p.y));
  const yMin = allY.length ? Math.min(...allY) - 1.5 : 15;
  const yMax = allY.length ? Math.max(...allY) + 1.5 : 30;
  const W = 680;
  const H = 228;
  const L = 58;
  const R = 44;
  const T = 18;
  const B = 32;
  const X = (x: number) => L + ((x + 10) / 20) * (W - L - R);
  const Y = (y: number) => T + ((yMax - y) / (yMax - yMin || 1)) * (H - T - B);

  return (
    <section className="ws-panel">
      <div className="ws-panel-head">
        <h2>隐含波动率曲线{expiry && ` · ${expiry}`}</h2>
      </div>
      {smileSeries.length > 0 ? (
        <div>
          <div className="c335-chart-legend">
            {smileSeries.map((s) => (
              <span key={s.name} className="c335-legend-item">
                <i className={s.prior ? "c335-legend-swatch--dashed" : "c335-legend-swatch"}
                  style={s.prior ? { borderColor: s.color } : { background: s.color }} />
                {s.name}
              </span>
            ))}
          </div>
          <div className="c335-chart-box">
            <svg viewBox={`0 0 ${W} ${H}`} className="c335-chart-svg cme-e1-chart-svg" role="img" aria-label="IV 偏斜截面图">
              <text x={L} y={12} className="c335-axis-label">IV %</text>
              {[0, 1, 2, 3, 4].map((i) => {
                const v = yMin + ((yMax - yMin) * i) / 4;
                const y = Y(v);
                return (
                  <g key={i}>
                    <line x1={L} x2={W - R} y1={y} y2={y} className="c335-grid-line" />
                    <text x={L - 8} y={y + 4} textAnchor="end" className="c335-axis-label">{v.toFixed(1)}</text>
                  </g>
                );
              })}
              <line x1={X(0)} x2={X(0)} y1={T} y2={H - B} stroke="var(--c335-gold)" strokeDasharray="5 4" />
              {anchors.map((label, i) => (
                <text key={label} x={X(i * 5 - 10)} y={H - 12} textAnchor="middle" className="c335-axis-label"
                  data-option-side={i < 2 ? "PUT" : i > 2 ? "CALL" : undefined}>{label}</text>
              ))}
              {smileSeries.map(series => (
                <g key={series.name}>
                  {series.segments.map(points => <g key={points[0].index}>
                    {points.length > 1 && <polyline fill="none" stroke={series.color} strokeWidth="2.2"
                      strokeDasharray={series.prior ? "6 4" : undefined}
                      points={points.map(p => `${X(p.x)},${Y(p.y)}`).join(" ")} />}
                    {points.map(p => <circle key={p.index} cx={X(p.x)} cy={Y(p.y)} r={3.6}
                      fill={series.color} stroke="var(--bg-surface)" strokeWidth="1.2">
                      <title>{`${series.name} · ${anchors[p.index]} · IV ${p.y.toFixed(2)}%`}</title>
                    </circle>)}
                  </g>)}
                </g>
              ))}
            </svg>
          </div>
        </div>
      ) : (
        <p className="q-note">本版没有可用的隐含波动率。</p>
      )}
      <p className="q-note">中间是平值（ATM），左边看跌，右边看涨。25Δ 靠近平值，10Δ 更远，反映更极端情形的定价。</p>
      <details className="cme-more cme-delta-guide">
        <summary>10Δ、25Δ 是什么意思？</summary>
        <p>Δ（Delta）表示期权价格对期货价格的敏感度。这里取绝对值，10Δ 表示 0.10，25Δ 表示 0.25。</p>
        <p>假设黄金期货每盎司涨 1 美元，其他条件不变，25Δ 看涨期权每盎司约涨 0.25 美元，10Δ 看涨期权约涨 0.10 美元。看跌期权变动方向相反。</p>
        <p>10 和 25 都不表示金价的涨跌幅，也不能直接当成涨跌概率。</p>
      </details>
    </section>
  );
}

export function CMEV338SmileTab({ snapshot, decision, onNavigateTab, selectedExpiry, onSelectExpiry, priorIV }: CMEV338SharedProps & {
  priorIV?: { data: CMEOptionsResponse | null; notice?: string };
}) {
  const { allByExpiry, activeByExpiry, hiddenCount, showAllExpiries, setShowAllExpiries, byExpiry } = useCMEModelExpiries(snapshot, decision);
  const [compareMonths, setCompareMonths] = useState(false);
  const activeRows = activeByExpiry.map(toSmileRow);
  const rows = byExpiry.map(toSmileRow);

  const near = activeRows[0];
  const far = activeRows[1];
  const focus = selectedExpiry ? rows.find(row => row.exp === selectedExpiry) : near;
  const comparison = resolveExpiryComparison(snapshot, decision);
  const pair = comparison && comparison.status !== "unavailable" ? comparison : null;
  const change = pair?.items.find(item => item.expiry === focus?.exp);
  const reference = !comparison ? priorIV?.data : null;
  const priorMonth = focus && reference?.data_source.expiries.includes(focus.exp) ? reference.gex.by_expiry[focus.exp] : null;
  const previousIV = change?.previous_iv ?? priorMonth?.iv_skew;
  const previous = focus && previousIV ? comparableLevels(focus, previousIV, change) : null;
  const priorDay = pair?.previous_trade_date ?? reference?.trade_date;
  const priorPhase = pair?.previous_phase ?? (reference && snapshotPhase(reference));
  const currentPhase = snapshotPhase(snapshot);
  const showPair = !!(focus && previous && priorDay && !compareMonths);
  const termSpread = near?.atm !== null && near?.atm !== undefined && far?.atm !== null && far?.atm !== undefined
    ? near.atm - far.atm
    : null;
  const monthOverview = compareMonths && previous !== null && termSpread !== null;

  const lines = showPair ? [
    { row: focus, name: "本期" },
    { row: previous, name: "上期" },
  ] : activeRows.slice(0, 3).map(row => ({ row, name: formatCMEExpiryLabel(row.exp) }));
  const columns: SmileColumn[] = showPair ? [
    { label: `上期 ${priorDay.slice(5)}`, levels: previous },
    { label: `本期 ${snapshot.trade_date.slice(5)}`, levels: focus, previous, change },
  ] : rows.map(row => {
    const item = compareMonths && previous ? pair?.items.find(item => item.expiry === row.exp) : undefined;
    const before = item?.previous_iv && comparableLevels(row, item.previous_iv, item);
    return {
      label: row.exp + (row.days !== null ? ` · 剩 ${formatNumber(row.days)} 日` : ""),
      levels: row, previous: before, change: before ? item : undefined,
    };
  });

  return (
    <div className="c335-view">
      <section className="ws-take cme-iv-conclusion" aria-label="波动率结论">
        <div className="ws-inline-head">
          <h2 className="fa-section-title">本期结论{monthOverview ? " · 各到期月" : focus && ` · ${formatCMEExpiryLabel(focus.exp)}`}</h2>
          {activeRows.length > 1 && <div className="seg" role="group" aria-label="切换结论到期月">
            {activeRows.map(row => <button key={row.exp} type="button" aria-pressed={!monthOverview && row.exp === focus?.exp}
              className={!monthOverview && row.exp === focus?.exp ? "active" : ""}
              onClick={() => { setCompareMonths(false); onSelectExpiry(row.exp); }}>
              {row.exp}
            </button>)}
          </div>}
        </div>
        {!monthOverview && <p>{focus && previous && atmReading(focus.atm, previous.atm, change?.atm_iv_change_pp)}
          {focus ? skewReading(focus, previous, change) : `${selectedExpiry ?? "本版"} 暂无可用的分月隐波，无法判断两侧保护的相对价格。`}</p>}
        {!showPair && termSpread !== null && near.atm !== null && far.atm !== null && <p>
          近月 {near.exp} 的平值隐波为 {near.atm.toFixed(2)}%，次月 {far.exp} 为 {far.atm.toFixed(2)}%。
          {termSpread === 0 ? "两个月持平。" : `近月比次月${termSpread > 0 ? "高" : "低"} ${pointGap(termSpread)}。`}
        </p>}
        {columns.map(col => col.change?.skew_explanation && (col.previous?.s25 != null || col.previous?.s10 != null) &&
          <p key={col.label}>{!showPair && <b>{col.change.expiry}　</b>}{col.change.skew_explanation}。</p>)}
        <div className="q-note">隐含波动率（IV）是从期权价格反推的年化波动率，不能单凭它判断金价涨跌。</div>
      </section>

      {priorIV?.notice ? <p className="q-note">{priorIV.notice}</p>
        : previous && priorDay ? <div className="ws-inline-head cme-iv-compare">
          <div className="seg" role="group" aria-label="隐波对比方式">
            <button type="button" aria-pressed={!compareMonths} className={!compareMonths ? "active" : ""}
              onClick={() => setCompareMonths(false)}>与上期对比</button>
            <button type="button" aria-pressed={compareMonths} className={compareMonths ? "active" : ""}
              onClick={() => setCompareMonths(true)}>本期各月</button>
          </div>
          <span>{priorDay} {phaseName(priorPhase)} → {snapshot.trade_date} {phaseName(currentPhase)}
            {priorPhase !== currentPhase && " · 初步与终版对比，变化可能包含公告修订"}
            {reference && " · 旧版仅并列已发布原值，未保存可比变化量"}
            {pair?.status === "partial" && changeReasons[pair.reason] && ` · ${changeReasons[pair.reason]}`}
          </span>
        </div>
        : reference || (pair && (!change || change.previous_iv)) ? <p className="q-note">{focus?.exp ?? selectedExpiry} 没有可比的上期数据，仅展示本期读数。</p>
        : <CMEExpiryChanges snapshot={snapshot} decision={decision} metric="iv" />}
      <div className="c335-grid-wide">
        <SmileCurve lines={lines} expiry={showPair ? focus.exp : undefined} />
        <section className="ws-panel cme-smile-levels">
          <div className="ws-panel-head">
            <h2>{showPair ? `两期隐波与偏斜 · ${focus.exp}` : "本期隐波与偏斜"}</h2>
            {!showPair && hiddenCount > 0 && <button type="button" className="c335-btn c335-btn--sm" onClick={() => setShowAllExpiries(v => !v)}>
              {showAllExpiries ? "仅看主力月" : `展开全部远月 (${allByExpiry.length})`}
            </button>}
          </div>
          {rows.length ? <SmileTable columns={columns} byDate={showPair} />
            : <p className="q-note">当前交易日暂无分月 IV 数据。</p>}
          <button type="button" className="c335-text-link" onClick={() => onNavigateTab("volatility")}>查看波幅与期限 →</button>
        </section>
      </div>
    </div>
  );
}
