import { useState } from "react";
import { AnalysisChartFrame, ChartPoint, scaleLinear, visualDomain } from "@/components/charts/AnalysisChart";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { beijingTime } from "@/components/dashboard/DashboardResearchBriefModel";
import type { GoldSpotProjection } from "@/types/gold-workspace";
import { goldNumber } from "./GoldEvidenceMatrix";
import { cmeRoleTone } from "./GoldReadingVisuals";

const roleLabel = (role: string) => ({ support: "支撑参考", primary_support: "主要支撑参考", secondary_support: "次级支撑参考",
  resistance: "阻力参考", primary_resistance: "主要阻力参考", secondary_resistance: "次级阻力参考", gamma_flip: "转换区域参考" }[role] ?? "结构参考");

export const spotProjectionReason = (code: string): string => ({
  research_not_current: "研究需更新", analysis_gc_levels_missing: "分析尚未提供可换算的GC区域",
  analysis_levels_limit_exceeded: "分析区域过多，待核验", specific_gc_quote_missing: "缺少具体GC合约的有效报价",
  verified_spot_quote_missing: "缺少有效现货报价", underlying_contract_missing: "尚未明确对应GC合约",
  underlying_contract_expired: "对应GC合约已过交割月",
  analysis_identity_mismatch: "区域与研究来源不一致", analysis_level_expired_or_unverified: "分析区域已失效或有效期待核验",
  analysis_unit_unverified: "GC分析区域单位尚未核验",
  analysis_conditions_or_sources_missing: "分析触发、失效条件或来源不完整", analysis_geometry_invalid: "分析区域数值待核验",
  synchronized_contract_pair_missing: "缺少同合约、同窗口的期现报价", quote_sources_disagree: "同步报价来源存在冲突",
  projected_geometry_invalid: "换算结果待核验", basis_expired: "期现价差已过期",
  projection_missing: "尚未取得已核验的期现换算", projection_invalid: "换算结果待核验",
  projection_identity_unverified: "换算与研究身份尚未核验", projection_unavailable: "暂未取得可用现货映射",
}[code] ?? "期现换算条件待核验");

export function GoldSpotProjectionPanel({ projection, reviewOnly }: { projection: GoldSpotProjection; reviewOnly: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? projection.levels : projection.levels.slice(0, 6);
  const [low, high] = visualDomain(shown.flatMap(row => [row.lower, row.upper]));
  const x = (value: number) => scaleLinear(value, [low, high], [170, 410]);
  const height = shown.length * 48 + 46;
  return <AnalysisChartFrame className="fa-card gold-level-map gold-reading-spot-chart" compact title="现货参考区域 · XAUUSD"
    subtitle="按分析区域与对应合约价差校准，尚未确认触发。"
    status={<FAStatusPill tone={reviewOnly ? "warn" : "info"}>{reviewOnly ? "快照参考 · 待重验" : "价差已校准 · 待确认"}</FAStatusPill>}
    legend={[{ label: "支撑参考", color: "var(--up)" }, { label: "阻力参考", color: "var(--down)" }, { label: "转换参考", color: "var(--warn)" }]}>
    <svg className="gold-reading-svg" viewBox={`0 0 560 ${height}`} role="group" aria-label="期现价差校准后的现货区域图">
      {[low, high].map(value => <g key={value}><line x1={x(value)} x2={x(value)} y1="8" y2={height - 30} className="gold-reading-chart-guide" />
        <text x={x(value)} y={height - 8} textAnchor="middle" className="gold-reading-axis-tick">{goldNumber(value)}</text></g>)}
      {shown.map((row, index) => {
        const tone = cmeRoleTone(row.role), y = index * 48 + 24;
        const price = row.price !== null ? goldNumber(row.price) : `${goldNumber(row.lower)}—${goldNumber(row.upper)}`;
        return <ChartPoint key={index} label={`${roleLabel(row.role)}：${price}美元/盎司；${row.futures_contract}；期现价差${goldNumber(row.basis)}；有效至${beijingTime(row.valid_until)}；原分析条件使用GC坐标`}>
          <text x="4" y={y - 3} className={`gold-reading-axis-label gold-tone--${tone}`}>{roleLabel(row.role)}</text>
          <text x="4" y={y + 13} className="gold-reading-axis-tick">{row.futures_contract}</text>
          <line x1="170" x2="410" y1={y} y2={y} className="gold-reading-chart-guide" />
          {row.price !== null ? <circle cx={x(row.price)} cy={y} r="6" fill={`var(--${tone})`} /> : <rect x={x(row.lower)} y={y - 7} width={Math.max(x(row.upper) - x(row.lower), 2)} height="14" rx="3" fill={`var(--${tone})`} />}
          <text x="426" y={y + 4} className="gold-reading-chart-value">{price}</text>
        </ChartPoint>;
      })}
    </svg>
    {projection.levels.length > 6 ? <button type="button" className="gold-text-button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? "收起" : `展开其余${projection.levels.length - 6}个区域`}</button> : null}
    {projection.status === "partial" ? <p className="fa-muted-text">部分区域未通过校验：{projection.reason_codes.map(spotProjectionReason).join("；")}</p> : null}
    <ResearchDetails label="换算依据与原分析条件">{shown.map((row, index) => <div key={index} className="gold-reading-factor-detail">
      <p className="fa-body-text">{row.futures_contract} · 期现价差（GC−现货） {goldNumber(row.basis)} 美元/盎司</p>
      <p className="fa-muted-text">同步报价：GC {goldNumber(row.gc_quote)} · 现货 {goldNumber(row.spot_quote)} 美元/盎司</p>
      <p className="fa-body-text">原GC区域 {goldNumber(row.source_gc_lower)}{row.source_gc_upper !== row.source_gc_lower ? `—${goldNumber(row.source_gc_upper)}` : ""} · 换算后 {row.price !== null ? goldNumber(row.price) : `${goldNumber(row.lower)}—${goldNumber(row.upper)}`}</p>
      <p className="fa-muted-text">价差观测 {beijingTime(row.basis_observed_at)} · 有效至 {beijingTime(row.valid_until)}</p>
      <p className="fa-body-text">原分析条件（GC坐标）：{row.activation}</p><p className="fa-body-text">原失效条件（GC坐标）：{row.invalidation}</p>
      <p className="fa-muted-text">上述原条件保留期货坐标；换算后的现货区域仅供观察。</p>
      {row.source_refs.map((ref, sourceIndex) => <p key={sourceIndex} className="fa-muted-text">{String(ref.source ?? "分析来源")} · {String(ref.observation_id ?? ref.reference ?? "报告记录")}</p>)}
    </div>)}</ResearchDetails>
  </AnalysisChartFrame>;
}
