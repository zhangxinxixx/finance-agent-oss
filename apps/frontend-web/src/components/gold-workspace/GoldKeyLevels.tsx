import { beijingTime } from "@/components/dashboard/DashboardResearchBriefModel";
import { useState } from "react";
import { Link } from "react-router-dom";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { goldNumber } from "./GoldEvidenceMatrix";
import { AnalysisChartFrame } from "@/components/charts/AnalysisChart";
import { cmeRoleTone, GoldReadingCmeMap } from "./GoldReadingVisuals";
import { GoldSpotProjectionPanel, spotProjectionReason } from "./GoldSpotProjectionPanel";

const role = (value: unknown) => ({ support: "支撑观察", resistance: "阻力观察", confirmation: "收复关口",
  trigger: "触发观察", invalidation: "失效观察", reclaim: "收复关口" }[String(value)] ?? "结构观察位");

function LevelState({ value }: { value: unknown }) {
  const validity = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const label = ({ active: "报告标记有效", expired: "已过期", historical: "历史参考", unavailable: "不可用" } as Record<string, string>)[String(validity.status)] ?? "有效性未核验";
  return <p className="fa-muted-text">{label}{typeof validity.valid_until === "string" ? ` · 截至 ${beijingTime(validity.valid_until)}` : ""}</p>;
}

export function NumericCondition({ text }: { text: string }) {
  return <>{text.split(/(\d[\d,]*(?:\.\d+)?)/g).map((part, index) => /^\d/.test(part)
    ? <strong key={index} className="gold-condition-number">{part}</strong> : part)}</>;
}

export function GoldSpotLevels({ data, reviewOnly = false }: { data: GoldWorkspace; reviewOnly?: boolean }) {
  const r = data.research;
  const projection = data.spot_projection;
  const topic = r.topics.find(row => row.key === "levels" && row.status !== "unavailable");
  // Keep only explicit XAUUSD/spot sentences from the report. Numbers in this
  // prose remain source text; GC-only sentences must never become spot levels.
  const spotSentences = (value: string) => value.split(/(?<=[。！？\n])/)
    .filter(sentence => /XAUUSD|现货/i.test(sentence) && !/\bGC\b/i.test(sentence)).join("");
  const facts = topic ? spotSentences(topic.facts || topic.judgment) : "";
  const invalidation = topic ? spotSentences(topic.falsification) : "";
  const reviewNotice = reviewOnly || r.status !== "current";
  if (projection?.levels.length) return <GoldSpotProjectionPanel projection={projection} reviewOnly={reviewOnly} />;
  return <section className="fa-card gold-level-map" aria-label="黄金现货关键位地图">
    <header className="gold-section-header"><h2 className="fa-section-title">现货关键点位 <span className="fa-label">XAUUSD</span></h2>
      <FAStatusPill tone={r.status === "current" && !reviewOnly && (r.key_levels.length || facts) ? "info" : r.key_levels.length || data.cme_structure.levels.length || facts ? "warn" : "dim"}>{r.key_levels.length ? "报告点位" : facts ? "报告观察" : data.cme_structure.levels.length ? "待价差校准" : "暂无点位"}</FAStatusPill></header>
    {reviewNotice ? <p className="gold-notice fa-body-text">以下为读取时的点位状态；不确认当前有效性或触发。</p> : null}
    {r.key_levels.length ? <ol className="gold-price-ladder">{r.key_levels.map((row, index) => <li key={index}>
      <span className={`gold-level-marker gold-reading-level-marker--${cmeRoleTone(String(row.role))}`} /><strong>{goldNumber(row.price as number)}</strong><span className={`gold-tone--${cmeRoleTone(String(row.role))}`}>{role(row.role)}</span>
      <p className="fa-body-text">触发：{typeof row.activation === "string" ? row.activation : "未提供"}</p>
      <p className="fa-muted-text">失效：{typeof row.invalidation === "string" ? row.invalidation : "未提供"}</p>
      <LevelState value={row.validity} /></li>)}</ol>
      : facts ? <div className="gold-spot-prose"><p className="fa-body-text"><NumericCondition text={facts} /></p>
        {invalidation ? <p className="fa-body-text gold-tone--warn"><strong>改判条件：</strong><NumericCondition text={invalidation} /></p> : null}
        <span className="fa-muted-text">原研究点位需重验，当前尚未确认触发。</span></div>
      : <div className="gold-reading-empty"><strong className="fa-card-title">本报告未提供现货点位</strong>
        <p className="fa-muted-text">{projection?.reason_codes.length ? projection.reason_codes.slice(0, 2).map(spotProjectionReason).join("；") : data.cme_structure.levels.length ? "期现价差尚未核验，暂不换算GC结构。" : "历史摆动记录保留在报告中。"}</p></div>}
    {topic && (facts || invalidation) ? <ResearchDetails label="查看点位的完整研究依据"><p>研究数据时点：{r.research_identity?.data_as_of ? beijingTime(r.research_identity.data_as_of) : "未知"}</p>
      <MarkdownViewer content={[facts, invalidation].filter(Boolean).join("\n\n")} readingMode="full" /></ResearchDetails> : null}
  </section>;
}

export function GoldCmeLevels({ data, reviewOnly = false }: { data: GoldWorkspace; reviewOnly?: boolean }) {
  const cme = data.cme_structure;
  const [expanded, setExpanded] = useState(false);
  const priority = cme.levels.filter(level => ["primary_support", "primary_resistance", "gamma_flip"].includes(level.role));
  const others = cme.levels.filter(level => !priority.includes(level));
  const shown = expanded ? [...priority, ...others] : [...priority, ...others].slice(0, 6);
  return <AnalysisChartFrame className="fa-card gold-level-map gold-cme-levels gold-reading-level-chart" compact title="CME关键价位 · GC期货"
    subtitle={<><span>OI／模型GEX结构参考；GC价位不直接用于现货执行。</span><span className="gold-reading-chart-date">公报交易日：{cme.trade_date ?? "未提供"} · 高价在上，区间按上沿排列</span></>}
    status={<FAStatusPill tone="warn">{cme.status === "unavailable" ? "结构待核验" : cme.status === "historical" ? "历史结构" : cme.version_type === "FINAL" ? "终版结构" : "初步版结构"}</FAStatusPill>}
    legend={shown.length ? [{ label: "支撑结构", color: "var(--up)" }, { label: "阻力结构", color: "var(--down)" }, { label: "转换区域", color: "var(--warn)" }, { label: "其他结构", color: "var(--info)" }] : undefined}>
    {reviewOnly ? <p className="gold-notice fa-body-text">以下保留上次读取的GC结构；当前资格与期现基差需核验。</p> : null}
    {shown.length ? <GoldReadingCmeMap levels={shown} tradeDate={cme.trade_date} /> : <p className="fa-muted-text">当前CME结构读数未能核验，待来源恢复后展示。</p>}
    {cme.levels.length > 6 ? <button className="gold-text-button" type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? "收起次级点位" : `展开其余${cme.levels.length - 6}个点位`}</button> : null}
    <ResearchDetails label="查看CME模型口径与来源"><p>公报交易日：{cme.trade_date ?? "未提供"} · {cme.version_type ?? "版本未核验"}</p>
      <p>报告参考锚：{goldNumber(cme.reference_price)}美元/盎司，属于报告模型参考，非当前GC报价。</p>
      <p>{cme.note}</p><p>GEX为模型估算，不是交易商真实库存；本图始终保留GC坐标。</p></ResearchDetails>
    <Link to="/cme-options" className="gold-text-button">查看独立 CME 结构与来源 →</Link>
  </AnalysisChartFrame>;
}

export function GoldEnvironmentWatch({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  const watch = data.environment_watch;
  return <section className="fa-card gold-environment-watch" aria-label="黄金环境改判具体数值">
    <header className="gold-section-header"><h2 className="fa-section-title">环境改判：具体观察值</h2><FAStatusPill tone="warn">{reviewOnly ? "等待核验" : "下一轮比较基准"}</FAStatusPill></header>
    <p className="fa-body-text">利率和美元共同改善才支持修复；同时恶化则增加下行压力。</p>
    {watch.conditions.length ? <div className="gold-impact-balance">{(["supportive", "pressure"] as const).map(direction =>
      <div key={direction} className={`gold-impact-group gold-impact-group--${direction === "supportive" ? "up" : "down"}`}>
        <h3 className={`fa-card-title gold-tone--${direction === "supportive" ? "up" : "down"}`}>{direction === "supportive" ? "利好变化：修复条件改善" : "利空变化：下行压力增加"}</h3>
        <ul>{watch.conditions.map(condition => <li key={condition.key}><span>{condition.label}：</span>
          <span><NumericCondition text={direction === "supportive" ? condition.supportive_condition : condition.pressure_condition} /></span></li>)}</ul></div>)}</div>
      : <p className="fa-muted-text">需要可核验的利率与美元读数才能给出具体比较值。</p>}
    <p className="fa-muted-text">比较基准用于观察下一轮变化，不代表已确认反转；仍需配合现货关键位的收复或跌破。</p>
    <ResearchDetails label="查看改判条件的依据与限制"><p>{watch.note}</p>
      {watch.conditions.map(row => <p key={row.key}>{row.label} · {beijingTime(row.observed_at)} · 基准{goldNumber(row.value)}{row.unit}</p>)}</ResearchDetails>
  </section>;
}
