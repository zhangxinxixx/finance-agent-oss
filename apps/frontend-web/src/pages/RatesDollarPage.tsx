import { useQuery } from "@tanstack/react-query";
import { fetchRatesEdition, type RateWindow } from "@/adapters/ratesEdition";
import { workspaceEditionBinding, type EditionIdentity } from "@/adapters/editionEvidence";
import { NominalCurve, RealRates, Transmission, Turning, WindowPicker, rateSections, type Section } from "@/components/rates/RatesTermStructure";
import { FundingWorkspace, InflationAndGrowth, PolicyPricing, policyEditions, liquidityIndicators } from "@/components/rates/RatesMacroSections";
import "@/styles/gold-research-reading.css";
import "@/styles/research-reference.css";
import { GoldResearchTopics } from "@/components/gold-workspace/GoldResearchTopics";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { readerSource } from "@/lib/readerLabels";
import { readableWarning } from "@/lib/researchReading";
import { RefreshCw } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { researchTime } from '@/components/gold-workspace/goldPresentation';

import { macroPublicationSourceLabel } from "@/adapters/macroDetail";
import { AnalysisChartEmpty } from "@/components/charts/AnalysisChart";
import { FACard } from "@/components/shared/FACard";
import { FAStatusPill,type FAStatusTone } from "@/components/shared/FAStatusPill";
import { RegisteredResearch } from "@/components/gold-workspace/RegisteredResearch";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { TopicBrief } from "@/components/gold-workspace/TopicBrief";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { useGoldWorkspace } from "@/hooks/useGoldWorkspace";
import { useMacroDetailEvidence } from "@/hooks/useMacroDetailEvidence";
import "@/styles/workbench-macro-detail.css";
import "@/styles/workbench-rates.css";
import type {
LiquidityMetricView,
LiquidityReadModel,
MacroGrowthMetricView,
MacroIndicatorView,
MacroInflationSeriesView,
MacroLatestResponse,
} from "@/types/market-monitor";

function macroNumber(value: number | null | undefined, digits = 2): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "—";
}

const BUSINESS_STATUS_LABELS: Record<string, string> = {
  available: "可用",
  blocked: "已阻断",
  done: "已完成",
  error: "读取失败",
  failed: "失败",
  fallback: "已降级",
  fresh: "当前可用",
  historical: "历史结果",
  not_collected: "尚未采集",
  not_published: "尚未发布",
  observe: "仅供观察",
  ok: "检查通过",
  partial: "部分可用",
  pass: "质量检查通过",
  pending: "等待核验",
  proven: "输入身份已证明",
  publishable: "可发布",
  ready: "结果已准备",
  stale: "来源已陈旧",
  unknown: "状态未知",
  unavailable: "不可用",
  unproven: "输入身份未证明",
};

function businessStatusLabel(value: string | null | undefined, fallback = "状态待核验"): string {
  const normalized = value?.trim().toLowerCase();
  if (!normalized) return fallback;
  return BUSINESS_STATUS_LABELS[normalized] ?? fallback;
}

function businessStatusTone(value: string | null | undefined): FAStatusTone {
  switch (value?.trim().toLowerCase()) {
    case "available":
    case "done":
    case "fresh":
    case "ok":
    case "pass":
    case "proven":
    case "publishable":
    case "ready":
      return "info";
    case "failed":
    case "error":
    case "unavailable":
      return "down";
    case "partial":
    case "blocked":
    case "fallback":
    case "not_collected":
    case "not_published":
    case "pending":
    case "stale":
    case "unproven":
      return "warn";
    case "unknown":
      return "dim";
    default:
      return "neutral";
  }
}

const MACRO_REASON_LABELS: Record<string, string> = {
  dws_factor_unavailable: "政策路径结果不可用",
  factor_stale: "结果来源已陈旧",
  latest_collection_failed_cached_snapshot: "最新采集失败，页面保留已缓存快照",
  latest_collection_not_materialized: "最新采集尚未形成可读结果",
  source_stale: "来源已陈旧",
};

function macroReasonLabel(value: string | null | undefined): string {
  if (!value) return "说明尚未提供";
  return MACRO_REASON_LABELS[value] ?? readableWarning(value);
}

function validDateOnly(value: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const candidate = new Date(Date.UTC(year, month - 1, day));
  if (candidate.getUTCFullYear() !== year || candidate.getUTCMonth() !== month - 1 || candidate.getUTCDate() !== day) return null;
  return value;
}

function formatChinaInstant(value: string): string {
  if (!value) return "未提供";
  const trimmed = value.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return validDateOnly(trimmed) ?? "日期待核验";
  if (!/(?:Z|[+-]\d{2}:\d{2})$/i.test(trimmed)) return "时间待核验";
  const instant = new Date(trimmed);
  if (!Number.isFinite(instant.getTime())) return "时间待核验";
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    calendar: "iso8601",
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(instant);
  const part = (type: string) => parts.find(item => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}:${part("second")}（北京时间）`;
}

function macroDate(value: string | null | undefined): string {
  return value ? formatChinaInstant(value) : "未提供";
}

function macroRelease(value: string | null | undefined, time: string | null | undefined, timezone: string | null | undefined): string {
  const date = value ? formatChinaInstant(value) : "日期未提供";
  if (!time) return date;
  return `${date} ${time}${timezone ? `（${timezone}）` : "（发布时区未提供）"}`;
}

function macroIndicatorLabel(key: string, metric: MacroIndicatorView | null): string {
  if (key === "REAL10Y") return "10Y 实际利率 · 官方 TIPS（REAL10Y）";
  if (key === "REAL_10Y") return "10Y 实际利率 · 合成估算（REAL_10Y）";
  if (key === "DXY") return "美元指数 DXY";
  if (key === "US03M") return "3个月名义收益率";
  if (key === "US02Y") return "2年名义收益率";
  if (key === "US05Y") return "5年名义收益率";
  if (key === "US10Y") return "10年名义收益率";
  if (key === "US30Y") return "30年名义收益率";
  if (key === "T10YIE") return "10年通胀补偿";
  if (key === "BROAD_DOLLAR") return "广义美元指数（Broad Dollar）";
  if (key === "YIELD_SPREAD_2Y_3M") return "2Y−3M 期限利差";
  if (key === "YIELD_SPREAD_10Y_2Y") return "10Y−2Y 期限利差";
  if (key === "YIELD_SPREAD_30Y_10Y") return "30Y−10Y 期限利差";
  return metric?.label || key;
}

function macroStatusTone(metric: MacroIndicatorView | null): FAStatusTone {
  if (!metric || metric.value === null) return "dim";
  return businessStatusTone(metric.status);
}

function macroStatusLabel(metric: MacroIndicatorView | null): string {
  if (!metric || metric.value === null) return metric?.reason ? macroReasonLabel(metric.reason) : "未知 / 未提供";
  return businessStatusLabel(metric.status, "读数状态待核验");
}

function macroSourceLabel(metric: MacroIndicatorView | null): string {
  const refs = metric?.source_refs ?? [];
  const labels = refs.map(ref => macroSourceValue(String(ref.label ?? ref.source_name ?? ref.source ?? ref.symbol ?? ""))).filter(Boolean);
  return [...new Set(labels)].join("、") || "来源记录未提供";
}

function macroSourceValue(value: string): string {
  const normalized = value.trim().toLowerCase();
  if (!normalized) return "";
  if (normalized === "treasury_rates") return "美国财政部";
  if (normalized === "cnbc") return "CNBC 行情";
  const publicationLabel = macroPublicationSourceLabel(normalized);
  if (publicationLabel) return publicationLabel;
  const marketLabel = readerSource(value, "来源待核验");
  if (marketLabel !== "来源待核验" && marketLabel !== "来源未提供" && marketLabel !== "已关联依据记录") return `市场数据 · ${marketLabel}`;
  return /[\u3400-\u9fff]/.test(value) ? value : "来源待核验";
}

function changeLabel(value: number | null, unit: string): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  if (unit === "%") return `${sign}${Number((value * 100).toFixed(2))} bp`;
  return `${sign}${macroNumber(value)} ${unit || "原始单位"}`;
}

function MacroSource({ metric }: { metric: MacroIndicatorView | null }) {
  const refs = metric?.source_refs ?? [];
  const unique = refs.filter((ref, index) => refs.findIndex(item => item.source === ref.source && item.source_url === ref.source_url) === index);
  return <span className="research-macro-sources">{unique.length ? unique.map((ref, index) => {
    const label = macroSourceValue(String(ref.source ?? '')) || '来源记录';
    const url = typeof ref.source_url === 'string' && /^https?:\/\//.test(ref.source_url) ? ref.source_url : null;
    return url ? <a key={index} href={url} target="_blank" rel="noreferrer" title={`采集：${macroDate(typeof ref.retrieved_at === 'string' ? ref.retrieved_at : null)}`}>{label} ↗</a> : <span key={index}>{label}</span>;
  }) : '来源记录未提供'}</span>;
}

function ChangeValue({ label, value, unit }: { label: string; value: number | null; unit: string }) {
  const finite = value !== null && Number.isFinite(value);
  const arrow = !finite ? "" : value > 0 ? "↗ " : value < 0 ? "↘ " : "";
  const cls = !finite ? "" : value > 0 ? " is-up" : value < 0 ? " is-down" : "";
  return (
    <span className={`rates-dollar-delta${cls}`}>
      {label}：<b>{arrow}{changeLabel(value, unit)}</b>
    </span>
  );
}

function MacroIndicatorRow({ metric, label, detail }: { metric: MacroIndicatorView | null; label?: string; detail?: string }) {
  const displayLabel = label || macroIndicatorLabel(metric?.symbol || "", metric);
  const missing = !metric || metric.value === null;
  return (
    <div className={`rates-dollar-indicator-row${missing ? " is-missing" : ""}`}>
      <div className="rates-dollar-indicator-row__name">
        <strong>{displayLabel}</strong>
        {detail ? <span>{detail}</span> : null}
      </div>
      <div className="rates-dollar-indicator-row__value">
        <strong className="fa-num">{missing ? "—" : macroNumber(metric.value)}{!missing && metric.unit ? ` ${metric.unit}` : ""}</strong>
        {!(!missing && macroStatusLabel(metric) === "读数状态待核验") ? (
          <FAStatusPill tone={macroStatusTone(metric)} dot={false}>{macroStatusLabel(metric)}</FAStatusPill>
        ) : null}
      </div>
      {!missing ? (
        <div className="rates-dollar-indicator-row__meta">
          <span>观察：{macroDate(metric?.date)}</span>
          <span title={`比较起点：${macroDate(metric?.previous_date)}`}><ChangeValue label="日变动" value={metric?.daily_change ?? null} unit={metric?.unit || ""} /></span>
          <span title={`比较起点：${macroDate(metric?.weekly_anchor_date)}`}><ChangeValue label="周变动" value={metric?.weekly_change ?? null} unit={metric?.unit || ""} /></span>
        </div>
      ) : null}
      {macroSourceLabel(metric) !== "来源记录未提供" || metric?.reason ? (
        <div className="rates-dollar-indicator-row__source">
          {macroSourceLabel(metric) !== "来源记录未提供" ? <MacroSource metric={metric} /> : null}
          {metric?.reason ? <span>缺口：{metric.reason}</span> : null}
        </div>
      ) : null}
    </div>
  );
}

function MacroIndicatorPanel({
  title,
  description,
  keys,
  indicators,
  accent = "none",
}: {
  title: string;
  description: string;
  keys: string[];
  indicators: Record<string, MacroIndicatorView>;
  accent?: "brand" | "info" | "warn" | "none";
}) {
  return (
    <FACard title={title} description={description} accent={accent} className="rates-dollar-domain-panel">
      <div className="rates-dollar-indicator-list">
        {keys.map(key => {
          const metric = indicators[key] ?? null;
          return <MacroIndicatorRow key={key} metric={metric} label={macroIndicatorLabel(key, metric)} />;
        })}
      </div>
    </FACard>
  );
}

function localizeMacroDetailNote(value: string | null | undefined): string {
  if (!value) return "";
  const trimmed = value.trim();
  const normalized = trimmed.toLowerCase().replace(/[.\s-]+/g, "_").replace(/_+$/g, "");
  const map: Record<string, string> = {
    liquidity_observation_only: "仅作流动性观测，未形成方向结论",
    pce_observation_only: "仅作 PCE 物价观测",
    cpi_observation_only: "仅作 CPI 物价观测",
    stale_source: "来源更新滞后",
    missing_previous: "缺少前值对照",
    missing_weekly: "缺少周度锚点",
    missing_monthly: "缺少月度锚点",
    within_sla: "时效内",
    ttl_exceeded: "超过有效期",
    not_configured: "暂未配置",
    yoy_unavailable: "同比口径暂缺",
  };
  return map[normalized] ?? macroReasonLabel(trimmed);
}

const INFLATION_SERIES_LABELS: Record<string, string> = {
  CPIAUCSL: "美国 CPI（全部项目）",
  CPILFESL: "美国核心 CPI",
  PCEPI: "美国 PCE 物价指数",
  PCEPILFE: "核心 PCE 物价指数",
  PPIFIS: "美国 PPI 最终需求",
};

function InflationRow({ row }: { row: MacroInflationSeriesView }) {
  const title = INFLATION_SERIES_LABELS[row.series_key] ?? macroIndicatorLabel(row.series_key, null);
  return (
    <div className="rates-dollar-domain-row">
      <div><strong>{title}</strong>{row.symbol && row.symbol !== title ? <span>{row.symbol}</span> : null}</div>
      <div className="rates-dollar-domain-row__value"><strong className="fa-num">{row.level === null ? "—" : macroNumber(row.level)}</strong><FAStatusPill tone={businessStatusTone(row.status)} dot={false}>{businessStatusLabel(row.status)}</FAStatusPill></div>
      <div><span>环比：{row.mom_pct === null ? "—" : `${macroNumber(row.mom_pct)}%`}</span><span>同比：{row.yoy_pct === null ? "—" : `${macroNumber(row.yoy_pct)}%`}</span></div>
      <div><span>观察：{macroDate(row.observation_date)}</span><span>{row.yoy_basis || row.adjustment || "常规统计口径"}</span></div>
      {row.reason ? <small>{localizeMacroDetailNote(row.reason)}</small> : null}
    </div>
  );
}

function InflationPanel({ macro }: { macro: MacroLatestResponse | null }) {
  const inflation = macro?.inflation;
  const rows = inflation ? Object.values(inflation.series) : [];
  return (
    <FACard title="通胀" description="实际、环比与同比分项展示，缺失口径单独保留。" accent="warn" className="rates-dollar-domain-panel">
      {rows.length ? <div className="rates-dollar-domain-list">{rows.map(row => <InflationRow key={row.series_key} row={row} />)}</div> : <AnalysisChartEmpty message={<><strong>暂无通胀领域结果</strong><span>当前宏观快照未返回 inflation.series；不以 PCE/CPI 旧值填充。</span></>} />}
      {inflation?.as_of ? <p className="rates-dollar-domain-note">领域截至：{macroDate(inflation.as_of)}{inflation.inflation_type ? ` · 类型：${inflation.inflation_type}` : ""}</p> : null}
      {inflation?.limitations.length ? <p className="rates-dollar-domain-note">限制：{inflation.limitations.join("；")}</p> : null}
    </FACard>
  );
}

function GrowthRow({ row }: { row: MacroGrowthMetricView }) {
  return (
    <div className="rates-dollar-domain-row">
      <div><strong>{row.label || row.symbol}</strong><span>{row.symbol}</span></div>
      <div className="rates-dollar-domain-row__value"><strong className="fa-num">{row.value === null ? "—" : macroNumber(row.value)}{row.value !== null && row.unit ? ` ${row.unit}` : ""}</strong><FAStatusPill tone={businessStatusTone(row.status)} dot={false}>{businessStatusLabel(row.status)}</FAStatusPill></div>
      <div><span>参考期：{row.reference_period || "未提供"}</span><span>变化：{row.change === null ? "—" : macroNumber(row.change)}</span></div>
      <div><span>观察：{macroDate(row.observation_date)}</span><span>发布：{macroRelease(row.release_date, row.release_time, row.expected_release_timezone)}</span></div>
      {row.reason || row.source_staleness ? <small>{localizeMacroDetailNote(row.reason || row.source_staleness)}</small> : null}
    </div>
  );
}

function GrowthPanel({ macro }: { macro: MacroLatestResponse | null }) {
  const growth = macro?.growth;
  const rows = growth ? Object.values(growth.metrics) : [];
  return (
    <FACard title="增长与就业" description="展示参考期、观察日、发布时点与数据质量。" accent="info" className="rates-dollar-domain-panel">
      {rows.length ? <div className="rates-dollar-domain-list">{rows.map(row => <GrowthRow key={row.symbol} row={row} />)}</div> : <AnalysisChartEmpty message={<><strong>暂无增长领域结果</strong><span>当前宏观快照未返回 growth.metrics；不填入预测或演示值。</span></>} />}
      {growth?.as_of ? <p className="rates-dollar-domain-note">领域截至：{macroDate(growth.as_of)}</p> : null}
      {growth?.warnings.length ? <p className="rates-dollar-domain-note">警告：{growth.warnings.join("；")}</p> : null}
      {growth?.unavailable_symbols.length ? <p className="rates-dollar-domain-note">未提供：{growth.unavailable_symbols.join("、")}</p> : null}
    </FACard>
  );
}

function liquidityMetricValue(metric: LiquidityMetricView): string {
  return metric.value === null ? "—" : `${macroNumber(metric.value)}${metric.unit ? ` ${metric.unit}` : ""}`;
}

function LiquidityMetricRow({ metric }: { metric: LiquidityMetricView }) {
  const comparison = metric.comparison;
  const anchors = [
    comparison.previous.date ? `前值 ${macroNumber(comparison.previous.value)} · ${macroDate(comparison.previous.date)}` : null,
    comparison.weekly.date ? `周锚 ${macroNumber(comparison.weekly.value)} · ${macroDate(comparison.weekly.date)}` : null,
    comparison.monthly.date ? `月锚 ${macroNumber(comparison.monthly.value)} · ${macroDate(comparison.monthly.date)}` : null,
  ].filter((value): value is string => Boolean(value));
  return (
    <div className="rates-dollar-domain-row">
      <div><strong>{metric.label || metric.symbol}</strong><span>{metric.symbol}</span></div>
      <div className="rates-dollar-domain-row__value"><strong className="fa-num">{liquidityMetricValue(metric)}</strong><FAStatusPill tone={businessStatusTone(metric.status)} dot={false}>{businessStatusLabel(metric.status)}</FAStatusPill></div>
      <div><span>观察：{macroDate(metric.date)}</span><span>周变动：{changeLabel(metric.weekly_change, metric.unit)}</span></div>
      <div><span>{anchors.join("；") || "比较锚点未提供"}</span><span>来源：{metric.source_refs.length ? `${metric.source_refs.length} 条精确绑定` : "来源绑定未提供"}</span></div>
      {metric.quality.gaps.length ? <small>质量说明：{metric.quality.gaps.map(g => localizeMacroDetailNote(g)).join("、")}</small> : null}
    </div>
  );
}

function LiquidityProjectionPanel({ evidence }: { evidence: ReturnType<typeof useMacroDetailEvidence> }) {
  const source = evidence.liquidity;
  const view: LiquidityReadModel | null = source?.data ?? null;
  const groups = view ? Object.values(view.groups) : [];
  const status = source?.error && view ? "刷新失败 · 沿用上次观察" : view ? businessStatusLabel(view.status, "观察已返回") : source?.isLoading ? "正在读取" : source?.error ? "读取失败" : "未提供";
  const tone: FAStatusTone = source?.error ? "warn" : view ? businessStatusTone(view.status) : "dim";
  return (
    <FACard title="流动性背景观察" description="按数量、资金价格与信用分组独立展示原始指标与来源，不计算净流动性。" accent="info" className="rates-dollar-domain-panel rates-dollar-liquidity-panel">
      <div className="rates-dollar-fedwatch-head"><FAStatusPill tone={tone} dot={false}>{status}</FAStatusPill><span>观察日：{macroDate(view?.trade_date)}</span></div>
      {source?.error && view ? <p className="rates-dollar-inline-warning">本次流动性观察刷新失败；页面保留上次已入库结果，但不把它标为当前有效。</p> : null}
      {groups.length ? <div className="rates-dollar-liquidity-groups">{groups.map(group => <section key={group.key} className="rates-dollar-liquidity-group"><div className="rates-dollar-liquidity-group__head"><strong>{group.label}</strong><FAStatusPill tone={businessStatusTone(group.status)} dot={false}>{businessStatusLabel(group.status)}</FAStatusPill></div><div className="rates-dollar-domain-list">{group.metrics.map(metric => <LiquidityMetricRow key={metric.symbol} metric={metric} />)}</div></section>)}</div> : <AnalysisChartEmpty message={<><strong>暂无流动性背景观察</strong><span>{view?.reason ? localizeMacroDetailNote(view.reason) : "当前结果暂缺流动性观察分组，不会在读取时以旧文件补齐。"}</span></>} />}
      <p className="rates-dollar-domain-note">数量、资金价格与信用读数保留各自观察时点，不拼接跨日净额。</p>
    </FACard>
  );
}

function FedWatchSummary({ evidence }: { evidence: ReturnType<typeof useMacroDetailEvidence> }) {
  const source = evidence.fedwatch;
  const latest = source.data;
  const meeting = latest?.next_meeting;
  const range = latest?.current_target_range;
  const health = latest?.source_health;
  const status = source.error && latest ? "刷新失败 · 沿用上次快照" : source.isLoading && latest ? "刷新中 · 沿用上次快照" : businessStatusLabel(health?.status || latest?.status, "未提供");
  const tone: FAStatusTone = source.error ? "warn" : latest ? businessStatusTone(health?.status || latest?.status) : "dim";
  return (
    <FACard title="FedWatch 政策预期" description="会议后的目标区间相对当前区间概率；非单次加息/降息胜率。" accent="info" className="rates-dollar-domain-panel">
      <div className="rates-dollar-fedwatch-head"><FAStatusPill tone={tone} dot={false}>{status}</FAStatusPill><span>快照：{macroDate(latest?.as_of)}</span></div>
      {source.error && latest ? <p className="rates-dollar-inline-warning">本次 FedWatch 刷新失败；页面保留上次快照，但不把它标为当前有效。</p> : null}
      {meeting ? <div className="rates-dollar-fedwatch-summary">
        <div><span>下一会议</span><strong>{meeting.meeting_date}</strong></div>
        <div><span>期望利率</span><strong>{meeting.expected_rate_pct === null ? "—" : `${macroNumber(meeting.expected_rate_pct)}%`}</strong></div>
        <div><span>当前目标区间</span><strong>{range && range.lower !== null && range.upper !== null ? `${macroNumber(range.lower)}–${macroNumber(range.upper)}%` : "未提供"}</strong></div>
      </div> : <AnalysisChartEmpty message={<><strong>暂无可核验的下一次会议</strong><span>缺少会议日期或完整政策路径，保留空态。</span></>} />}
      {meeting ? <div className="rates-dollar-probability-list">
        {[['低于当前区间', meeting.prob_below_current_target], ['等于当前区间', meeting.prob_at_current_target], ['高于当前区间', meeting.prob_above_current_target]].map(([label, value]) => <div key={String(label)}><span>{String(label)}</span><strong>{typeof value === "number" ? `${(value * 100).toFixed(1)}%` : "—"}</strong></div>)}
      </div> : null}
      <p className="rates-dollar-domain-note">来源健康：{businessStatusLabel(health?.status)}{health?.reason ? ` · ${macroReasonLabel(health.reason)}` : ""}；区间有效时间：{macroDate(range?.effective_at)}</p>
    </FACard>
  );
}

function MacroIdentityStrip({ macro, evidence, archived }: { macro: MacroLatestResponse | null; evidence: ReturnType<typeof useMacroDetailEvidence>; archived: boolean }) {
  const source = evidence.macro;
  const header = macro?.header;
  const qualityStatus = macro?.quality_status || header?.quality_status || header?.status;
  const status = archived ? "报告冻结输入" : source?.error && macro ? "刷新失败 · 沿用上次结果" : source?.isLoading && macro ? "刷新中 · 沿用上次结果" : macro ? businessStatusLabel(qualityStatus, "结果已返回") : source?.isLoading ? "正在读取" : source?.error ? "读取失败" : "未提供";
  const tone: FAStatusTone = source?.error ? "warn" : macro ? businessStatusTone(qualityStatus) : "dim";
  return (
    <section className="rates-dollar-identity" aria-label="宏观结果身份与数据质量">
      <div className="rates-dollar-identity__status"><FAStatusPill tone={tone} dot={false}>{status}</FAStatusPill><span>资产：{header?.asset || "XAUUSD"}</span></div>
      <div className="rates-dollar-identity__facts">
        <span>本轮更新：{macroDate(header?.computed_at)}</span>
        <span>数据截止：{macroDate(header?.analysis_cutoff)}</span>
      </div>
      <ResearchDetails label="查看宏观结果口径与状态边界">
        <p>输入已知：{macroDate(header?.input_known_at)} · 来源：{macroSourceValue(macro?.source || '') || '来源未提供'}</p>
        <p>质量：{businessStatusLabel(qualityStatus)}{header?.quality_reason ? ` · ${macroReasonLabel(header.quality_reason)}` : ''}</p>
        <dl className="rates-dollar-identity__details">
          <div><dt>输入状态</dt><dd>{businessStatusLabel(macro?.input_identity_status || header?.input_identity_status)}</dd></div>
          <div><dt>发布状态</dt><dd>{businessStatusLabel(macro?.publication_status || (header?.publishable === null || header?.publishable === undefined ? null : header.publishable ? "publishable" : "not_published"))}</dd></div>
          <div><dt>数据截至</dt><dd>{macroDate(header?.analysis_cutoff ?? macro?.as_of)}</dd></div>
        </dl>
      </ResearchDetails>
    </section>
  );
}

const RATE_TOPICS: Partial<Record<Section, readonly string[]>> = {
  curve: ["curve_policy"],
  turning: ["treasury_turn"],
  real: ["real_rates", "dollar"],
  transmission: ["gold_response"],
  policy: ["curve_policy", "labor"],
  inflation: ["growth_inflation", "labor"],
  liquidity: ["credit", "liquidity"],
  quantity: ["liquidity"],
};

export function ratesSection(value: string | null): Section {
  if (value === "research") return "research";
  return rateSections.find((s) => s.key === value)?.key ?? "curve";
}

function RatesResearch({ reportWorkspace }: { reportWorkspace?: GoldWorkspace }) {
  const [params, setParams] = useSearchParams();
  const section = ratesSection(params.get("section"));
  const windowParam = params.get("window");
  const period: RateWindow = windowParam === "month" || windowParam === "week" ? windowParam : "day";
  const liveWorkspace = useGoldWorkspace(!reportWorkspace, { includeOptions: false, includeCommentary: false });
  const workspace = reportWorkspace ? { ...liveWorkspace, data: reportWorkspace } : liveWorkspace;
  const evidence = useMacroDetailEvidence(!reportWorkspace);
  const edition = workspace.data?.research;
  const mismatch = edition && workspaceEditionBinding(edition) === "mismatched";
  const report = mismatch || edition?.status === "unavailable" ? undefined : edition;
  const id: EditionIdentity | null =
    report?.status !== "unavailable" &&
    report?.report_id &&
    report.run_id &&
    report.snapshot_id &&
    report.trade_date &&
    report.as_of
      ? {
          reportId: report.report_id,
          runId: report.run_id,
          snapshotId: report.snapshot_id,
          tradeDate: report.trade_date,
          asOf: report.as_of,
        }
      : null;
  const archive = useQuery({
    queryKey: ["rates-report-edition", id],
    enabled: Boolean(id) && (section === "turning" || (section !== "research" && !evidence.macro?.data && !evidence.macro?.isLoading)),
    queryFn: ({ signal }) => fetchRatesEdition(id!, signal),
    staleTime: 120_000,
    retry: false,
  });
  const latestMacro = evidence.macro?.data ?? null;
  const saved = archive.error ? null : (archive.data ?? null);
  const macro = latestMacro ?? saved?.macro ?? null;
  const ms = macro?.indicators ?? {};
  const savedSource = !latestMacro && Boolean(saved);
  const savedReport = savedSource ? report : undefined;
  const directLiquidity = evidence.liquidity?.data;
  const liquidity = directLiquidity ? liquidityIndicators(directLiquidity) : ms;
  const choose = (key: string, value: string) =>
    setParams((current) => {
      const next = new URLSearchParams(current);
      next.set(key, value);
      return next;
    });
  const onRefresh = () => {
    void workspace.refetch();
    evidence.refetch();
    if (id && (savedSource || archive.error || section === "turning")) void archive.refetch();
  };
  const props = { ms, report: savedReport, period };
  const sourceLabel = latestMacro
    ? evidence.macro?.error
      ? "上次宏观读数 · 刷新失败"
      : "宏观观察 · 最新读模型"
    : saved
      ? "历史研究 · 报告冻结输入"
      : "宏观读数待核验";
  const storedPolicy = policyEditions(evidence.fedwatch);
  const policyId = params.get("policy_at");
  const selectedPolicy = policyId
    ? storedPolicy.find((item) => item.snapshot_id === policyId)
    : storedPolicy[0];
  const fluidView = section === "quantity" || section === "liquidity";
  let detail = sourceLabel;
  let asOf = macro?.as_of;
  if (section === "policy") {
    detail = reportWorkspace ? "报告内政策证据" : policyId ? "所选 FedWatch 快照" : "最近保存的 FedWatch 快照";
    asOf = reportWorkspace ? report?.as_of : selectedPolicy?.as_of;
  } else if (section === "turning" && saved) {
    detail = "拐点诊断 · 报告冻结输入";
    asOf = saved.macro.as_of;
  } else if (fluidView && directLiquidity) {
    detail = evidence.liquidity?.error ? "上次流动性读数 · 刷新失败" : "独立流动性读数";
    asOf = directLiquidity.analysis_cutoff;
  }
  function selectSection(i: number) {
    choose("section", rateSections[i].key);
  }
  const researchSearch = new URLSearchParams(params);
  researchSearch.set("section", "research");
  return (
    <section
      className="finance-page-shell gold-workspace gold-research-page rates-dollar-page rates-reading"
      aria-label="宏观与利率研究"
    >
      <header className="gold-workspace-header">
        <div>
          <div className="research-title-line">
            <h1 className="fa-page-title">宏观与利率研究</h1>
            <span className="research-title-meta">
              {detail} · {researchTime(asOf)}
            </span>
          </div>
        </div>
        <div className="research-page-actions">
          <button
            type="button"
            className="v338-btn v338-btn-sm"
            onClick={onRefresh}
            disabled={workspace.loading || evidence.loading}
          >
            <RefreshCw size={12} /> 刷新宏观证据
          </button>
        </div>
      </header>
      {workspace.error && (
        <p className="rates-dollar-inline-warning" role="alert">
          {workspace.data ? "研究工作台刷新失败，仍显示上次快照。" : "研究工作台读取失败。"}
          {workspace.error.message}
        </p>
      )}
      <nav className="gold-reading-tabs" role="tablist" aria-label="宏观利率研究分区">
        {rateSections.map((item, i) => (
          <button
            type="button"
            key={item.key}
            id={"rate-tab-" + item.key}
            role="tab"
            aria-label={item.label}
            data-index={String(i + 1).padStart(2, "0")}
            aria-selected={section === item.key}
            aria-controls="rate-reading-section"
            tabIndex={section === item.key || (section === "research" && i === 0) ? 0 : -1}
            onClick={() => selectSection(i)}
            onKeyDown={(e) => {
              const n =
                e.key === "Home"
                  ? 0
                  : e.key === "End"
                    ? rateSections.length - 1
                    : e.key === "ArrowRight"
                      ? (i + 1) % rateSections.length
                      : e.key === "ArrowLeft"
                        ? (i + rateSections.length - 1) % rateSections.length
                        : null;
              if (n !== null) {
                e.preventDefault();
                selectSection(n);
                e.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>("button")[n]?.focus();
              }
            }}
          >
            {item.label}
          </button>
        ))}
      </nav>
      <div
        className="analysis-view"
        id="rate-reading-section"
        role="tabpanel"
        aria-label={section === "research" ? "研究解释与反证" : undefined}
        aria-labelledby={section === "research" ? undefined : "rate-tab-" + section}
      >
        {section !== "research" && <TopicBrief report={report} topicKeys={RATE_TOPICS[section] ?? []} />}
        {section === "curve" && <NominalCurve {...props} controls={<WindowPicker ms={ms} period={period} select={(v) => choose("window", v)} />} />}
        {section === "turning" && (
          <Turning
            ms={saved?.macro.indicators ?? ms}
            edition={saved}
            cutoff={params.get("through")}
            side={params.get("turn")}
            choose={choose}
          />
        )}
        {section === "real" && <RealRates {...props} />}
        {section === "transmission" && (
          <Transmission
            {...props}
            spot={workspace.data?.price}
            controls={<WindowPicker ms={ms} period={period} select={(v) => choose("window", v)} />}
          />
        )}
        {section === "policy" && reportWorkspace && <p><Link className="gold-text-button" to="/market-monitor#market-policy">查看独立 FedWatch 观测 →</Link></p>}
        {section === "policy" && !reportWorkspace && (
          <PolicyPricing
            fedwatch={evidence.fedwatch}
            ms={ms}
            macroAsOf={macro?.as_of ?? null}
            availableAt={
              savedSource
                ? (report?.research_identity?.generated_at ?? null)
                : (macro?.header.persisted_at ?? null)
            }
            snapshots={storedPolicy}
            current={selectedPolicy}
            meetingDate={params.get("meeting")}
            onSelectMeeting={(value) => choose("meeting", value)}
            onSelect={(value) => choose("policy_at", value)}
          />
        )}
        {section === "inflation" && <InflationAndGrowth macro={macro} report={savedReport} />}
        {(section === "quantity" || section === "liquidity") && (
          <FundingWorkspace
            ms={liquidity}
            quantity={section === "quantity"}
            report={directLiquidity ? undefined : savedReport}
            source={directLiquidity ? "独立流动性读模型" : sourceLabel}
          />
        )}
        {section === "research" && report && workspace.data && (
          <GoldResearchTopics
            data={workspace.data}
            reviewOnly={workspace.data.research.status !== "current" || Boolean(workspace.error)}
            groups={["macro"]}
            initialGroup="macro"
            selectedTopic={params.get("topic") ?? "dollar"}
            onSelectTopic={(t) => choose("topic", t)}
          />
        )}
        <div className="rates-reading-context">
          {evidence.macro?.error && section !== "policy" && !(fluidView && directLiquidity) && (
            <p role="status">
              宏观最新接口读取失败。
              {savedSource ? "上方宏观读数来自所标示的历史报告。" : evidence.macro.error.message}
            </p>
          )}
          {(section === "quantity" || section === "liquidity") && evidence.liquidity?.error && (
            <p role="status">
              独立流动性读模型暂缺。{directLiquidity ? "保留上次读取结果。" : "按上方注明的来源展示可读项目。"}
            </p>
          )}
          {mismatch && <p role="alert">报告身份与研究台账不一致，已关闭该版报告资料。</p>}
          {section === "research" && !report && <p role="status">没有可核验的研究主线报告。</p>}
          {archive.error && <p role="alert">报告证据读取失败。{archive.error.message}</p>}
          {!macro && archive.isFetching && <p role="status">正在读取对应报告的已核验端点…</p>}
          {section === "policy" && (evidence.fedwatch.error || evidence.fedwatch.history.error) && (
            <p role="alert">
              FedWatch 快照读取不完整。
              {evidence.fedwatch.error?.message || evidence.fedwatch.history.error?.message}
            </p>
          )}
          {macro && section !== "policy" && (
            <ResearchDetails label="来源、宏观坐标与原始读数">
              <MacroIdentityStrip macro={macro} evidence={evidence} archived={savedSource} />
              {section === "curve" || section === "real" || section === "transmission" ? (
                <>
                  <MacroIndicatorPanel
                    title="收益率与实际利率"
                    description="各期限与来源分别列示。"
                    accent="info"
                    keys={[
                      "US03M",
                      "US02Y",
                      "US05Y",
                      "US10Y",
                      "US30Y",
                      "REAL5Y",
                      "REAL10Y",
                      "REAL30Y",
                      ...(ms.REAL_10Y?.value != null ? ["REAL_10Y"] : []),
                      "BREAKEVEN_10Y",
                    ]}
                    indicators={ms}
                  />
                  <MacroIndicatorPanel
                    title="美元与期限边界"
                    description="广义美元和美元指数单独读取。"
                    accent="brand"
                    keys={[
                      "DXY",
                      "BROAD_DOLLAR",
                      "YIELD_SPREAD_2Y_3M",
                      "YIELD_SPREAD_10Y_2Y",
                      "YIELD_SPREAD_30Y_10Y",
                    ]}
                    indicators={ms}
                  />
                </>
              ) : null}
              {section === "inflation" && (
                <>
                  <InflationPanel macro={macro} />
                  <GrowthPanel macro={macro} />
                </>
              )}
              {(section === "quantity" || section === "liquidity") && directLiquidity && (
                <LiquidityProjectionPanel evidence={evidence} />
              )}
              {savedSource && report?.report_id && (
                <Link to={`/reports/${encodeURIComponent(report.report_id)}`}>同版研究报告 →</Link>
              )}
            </ResearchDetails>
          )}
          {section === "policy" && !reportWorkspace && (
            <ResearchDetails label="政策快照健康与比较依据">
              <FedWatchSummary evidence={evidence} />
            </ResearchDetails>
          )}
        </div>
      </div>
      <footer className="rates-dollar-page-footer">
        {section !== "research" && report && <Link to={`?${researchSearch}`} className="gold-text-button">研究解释与反证 →</Link>}
        <Link to={reportEditionLink("/dashboard/analysis#research-explanation", reportWorkspace?.research.report_id)} className="gold-text-button">
          黄金宏观背离 →
        </Link>
      </footer>
    </section>
  );
}
export function RatesDollarPage() {
  const [params] = useSearchParams();
  const reportId = params.get("report_id");
  return reportId === null ? <RatesResearch /> : <RegisteredResearch key={reportId} reportId={reportId} title="宏观与利率研究">
    {workspace => <RatesResearch reportWorkspace={workspace} />}
  </RegisteredResearch>;
}

export default RatesDollarPage;
