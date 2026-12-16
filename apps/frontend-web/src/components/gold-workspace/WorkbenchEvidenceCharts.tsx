import { GoldImpactBadge } from "@/components/shared/GoldImpactBadge";
import { legacyGoldImpact } from "@/components/shared/goldImpactPresentation";
import { createContext, useContext, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { AnalysisChartEmpty, AnalysisChartFrame, ChartPoint, pairedFiniteSegments, scaleLinear, visualDomain } from "@/components/charts/AnalysisChart";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import { validResearchTimestamp } from "@/adapters/researchEvidence";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { CMEOptionsDecisionOiChange, CMEOptionsDecisionResponse } from "@/types/cme-options";
import type { GoldFact, GoldImpact, GoldResearchTopic, GoldWorkspace } from "@/types/gold-workspace";
import type { WorkbenchCalendarData, WorkbenchFedWatchLatest, WorkbenchFedWatchSnapshot, WorkbenchEvidenceState } from "@/hooks/useWorkbenchEvidence";
import { factChange, goldNumber } from "./GoldEvidenceMatrix";
import { goldSourceLabel, researchTime as beijingTime, researchDate } from "./goldPresentation";
import { GoldHoldingsHistory, holdingsPoints } from "./GoldHoldingsHistory";

type TopicCopy = { summary?: string; condition?: string; asOf: string | null; source: string | null };

const TOPIC_COPY_KEYS: Record<string, string[]> = {
  "rates-dollar": ["curve_policy", "real_rates", "dollar"],
  "policy-inflation": ["growth_inflation", "labor", "curve_policy"],
  cme: ["options"],
  flows: ["flows", "liquidity", "credit"],
  "energy-risk": ["oil", "credit", "risks"],
  events: ["calendar", "state", "risks"],
};

const text = (value: string | null | undefined): string => value?.trim() ?? "";
const firstParagraph = (value: string | null | undefined): string => {
  const paragraph = text(value).split(/\n\s*\n/)[0]?.trim() ?? "";
  return paragraph;
};
const firstSentence = (value: string | null | undefined): string => {
  const paragraph = firstParagraph(value);
  if (!paragraph) return "";
  const match = paragraph.match(/^.*?[。！？!?]/);
  return (match?.[0] ?? paragraph).trim();
};
const numberText = (value: number | null | undefined, digits = 2): string => value == null ? "—" : goldNumber(value, digits);
const dateText = (value: string | null | undefined): string => value ? beijingTime(value) : "未提供";
const compactBeijingMinute = (value: string | null | undefined): string => {
  const formatted = dateText(value);
  return formatted.replace(/^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}):\d{2} 北京时间$/, "$1 北京时间");
};
const sourceText = (values: Array<string | null | undefined>): string => Array.from(new Set(values.filter(value => text(value)).map(goldSourceLabel))).join("、") || "来源未提供";
const targetRangeText = (snapshot: WorkbenchFedWatchSnapshot): string => {
  const range = snapshot.current_target_range;
  if (range?.lower !== null && range?.upper !== null && range?.lower !== undefined && range?.upper !== undefined) {
    return `${numberText(range.lower)}–${numberText(range.upper)}%`;
  }
  if (range?.midpoint !== null && range?.midpoint !== undefined) return `中点 ${numberText(range.midpoint)}%（区间未提供）`;
  return "区间未提供";
};

function topicCopy(topics: GoldResearchTopic[], reviewOnly: boolean): TopicCopy {
  const topic = topics.find(item => item.status !== "unavailable" && (item.judgment || item.sections.length || item.note));
  if (!topic || topic.status === "unavailable") {
    return { summary: undefined, condition: undefined, asOf: null, source: null };
  }
  const summary = reviewOnly
    ? "保留历史研究结论，等待本次数据核验。"
    : (firstSentence(topic.judgment) || firstSentence(topic.sections[0]?.content) || firstSentence(topic.note) || undefined);
  const condition = reviewOnly
    ? "返回最新工作台后重新核验改判条件。"
    : (firstSentence(topic.falsification) || firstSentence(topic.pending[0]) || undefined);
  return {
    summary,
    condition,
    asOf: topic.as_of,
    source: topic.basis === "verified_report_topics" ? "同一研究报告主题" : "研究摘要",
  };
}

const EvidenceRetryContext = createContext<(() => void) | null>(null);

function ChartEmpty({ message, detail }: { message: string; detail?: string }) {
  const retry = useContext(EvidenceRetryContext);
  return <AnalysisChartEmpty message={<><strong>暂无可绘制证据</strong><span>{message}</span>{detail ? <small>{detail}</small> : null}</>} onRetry={retry ?? undefined} />;
}

type WorkbenchTimeContext = Readonly<{ label: string; value: string | null | undefined; kind: "date" | "datetime" }>;

function timeContextText(item: WorkbenchTimeContext): string {
  const value = item.value;
  if (value == null || value === '') return "未提供";
  return item.kind === "date" ? researchDate(value) ?? "日期待核验" : compactBeijingMinute(value);
}

function ChartFrame({ title, subtitle, status, children, summary, condition, source, observedAt, unit, comparisonWindow, observedAtLabel = "观察时点", timeContext, detail, className = "" }: {
  title: string;
  subtitle?: string;
  status?: ReactNode;
  children: ReactNode;
  summary?: string;
  condition?: string;
  source?: string | null;
  observedAt?: string | null;
  unit?: string | null;
  comparisonWindow?: string | null;
  observedAtLabel?: "观察时点" | "交易日";
  timeContext?: ReadonlyArray<WorkbenchTimeContext>;
  detail?: ReactNode;
  className?: string;
}) {
  const timing = timeContext ?? [{
    label: observedAtLabel,
    value: observedAt,
    kind: observedAtLabel === "交易日" ? "date" as const : "datetime" as const,
  }];
  return <AnalysisChartFrame
    className={`workbench-analysis-frame ${className}`}
    compact
    title={title}
    subtitle={subtitle}
    status={status}
    summary={summary ? <><strong>结论：</strong>{summary}</> : undefined}
    condition={condition}
    source={source || "未提供"}
    observedAt={<>{timing.map((item, index) => <span key={`${item.label}-${index}`}>{index ? "；" : ""}{item.label}：{timeContextText(item)}</span>)}</>}
    unit={unit || "未提供"}
    comparisonWindow={comparisonWindow || "未提供"}
    detail={detail ? <details className="workbench-analysis-detail"><summary>查看原始依据</summary>{detail}</details> : undefined}
  >{children}</AnalysisChartFrame>;
}

function LoadingOrError({ loading, error, label }: { loading: boolean; error: Error | null; label: string }) {
  if (loading) return <div className="workbench-analysis-loading" role="status">正在读取{label}…</div>;
  if (error) return <ChartEmpty message={`${label}读取失败，其他板块继续显示。`} detail="可在对应专题页重试；本卡不沿用未知数据。" />;
  return null;
}

function factByKeys(data: GoldWorkspace | null, keys: string[]): GoldFact[] {
  return keys.map(key => data?.factors.find(fact => fact.key === key)).filter((fact): fact is GoldFact => Boolean(fact));
}

function valueRows(facts: GoldFact[]): GoldFact[] {
  return facts.filter(fact => fact.value !== null && Number.isFinite(fact.value));
}

function WorkspaceRatesState({ workspaceLoading, workspaceError }: { workspaceLoading: boolean; workspaceError: Error | null }) {
  const message = workspaceError
    ? "工作台利率读取失败"
    : workspaceLoading
      ? "工作台利率读取中"
      : "工作台利率尚未可用";
  return <div className="workbench-analysis-loading" role="status">
    <strong>{message}</strong>
    <span>工作台收益率因子返回后再绘制 2Y、10Y、30Y；宏观历史分面继续独立显示。</span>
  </div>;
}

const RATE_TENORS = [
  { key: "US02Y", label: "2Y", x: 80 },
  { key: "US10Y", label: "10Y", x: 260 },
  { key: "US30Y", label: "30Y", x: 440 },
] as const;

function rateDateGroups(facts: GoldFact[]): GoldFact[][] {
  const byDate = new Map<string, GoldFact[]>();
  for (const fact of facts) {
    const date = researchDate(fact.observed_at) ?? (validResearchTimestamp(fact.observed_at) ? beijingTime(fact.observed_at).slice(0, 10) : null);
    if (!date) continue;
    const group = byDate.get(date) ?? [];
    group.push(fact);
    byDate.set(date, group);
  }
  return [...byDate.entries()]
    .filter(([, group]) => group.length >= 2)
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([, group]) => group.sort((left, right) => RATE_TENORS.findIndex(item => item.key === left.key) - RATE_TENORS.findIndex(item => item.key === right.key)));
}

function ratePointX(key: string): number {
  return RATE_TENORS.find(item => item.key === key)?.x ?? 0;
}

function scaleY(value: number, min: number, max: number, top = 16, bottom = 112): number {
  return scaleLinear(value, [min, max], [bottom, top]);
}

type MacroPoint = { date: string; value: number };

function macroSeriesSegments(
  rows: MarketMonitorHistoryResponse["series"],
  key: keyof MarketMonitorHistoryResponse["series"][number],
): { datedRows: MarketMonitorHistoryResponse["series"]; segments: MacroPoint[][] } {
  const datedRows = rows
    .filter(row => researchDate(row.date))
    .slice()
    .sort((a, b) => Date.parse(a.date) - Date.parse(b.date));
  const segments: MacroPoint[][] = [];
  let current: MacroPoint[] = [];
  for (const row of datedRows) {
    const value = row[key];
    if (typeof value !== "number" || !Number.isFinite(value)) {
      if (current.length) segments.push(current);
      current = [];
      continue;
    }
    current.push({ date: row.date, value });
  }
  if (current.length) segments.push(current);
  return { datedRows, segments };
}

function RatesAndMacroChart({ data, history, historyLoading, historyError, reviewOnly, topics, workspaceLoading, workspaceError }: {
  data: GoldWorkspace | null;
  history: MarketMonitorHistoryResponse | null;
  historyLoading: boolean;
  historyError: Error | null;
  reviewOnly: boolean;
  topics: GoldResearchTopic[];
  workspaceLoading: boolean;
  workspaceError: Error | null;
}) {
  const rateFacts = factByKeys(data, ["US02Y", "US10Y", "US30Y"]);
  const rates = valueRows(rateFacts);
  const curveGroups = rateDateGroups(rates);
  const curveRows = curveGroups[0] ?? [];
  const curveDate = curveRows[0] ? dateText(curveRows[0].observed_at).slice(0, 10) : null;
  const copy = topicCopy(topics, reviewOnly);
  const rateValues = rates.map(row => row.value as number);
  const [rateMin, rateMax] = visualDomain(rateValues);
  const min = rateValues.length ? rateMin : 0;
  const max = rateValues.length ? rateMax : 0;
  const span = Math.max(max - min, 0.01);
  const macroSeries = [
    { key: "DXY", label: "美元指数", unit: "点" },
    { key: "REAL_10Y", label: "10年实际利率", unit: "%" },
    { key: "T10YIE", label: "10年通胀预期", unit: "%" },
  ];
  const historyRows = Array.isArray(history?.series) ? history.series : [];
  const macroFacets = macroSeries.map(series => {
    const { datedRows, segments } = macroSeriesSegments(historyRows, series.key as keyof MarketMonitorHistoryResponse["series"][number]);
    return { ...series, datedRows, segments, points: segments.flat() };
  });
  const commonMacroDates = macroFacets.find(facet => facet.datedRows.length)?.datedRows ?? [];
  const rawDetail = <div className="workbench-analysis-detail__body"><p>收益率图固定保留 2Y、10Y、30Y 横轴；只有至少两个期限同一观测日时连接线段，异日读数只保留各自点位。宏观分面各自使用原始单位和日期。</p></div>;
  const rateStatus = historyError && history
    ? "历史刷新失败 · 使用上次读数"
    : historyError
      ? "历史读取失败"
      : curveGroups.length ? "同日读数"
        : rates.length ? "独立点 · 不连线" : "曲线待补齐";
  return <ChartFrame title="利率与美元" subtitle="同日收益率曲线与宏观分面 · 美元、实际利率与通胀预期" status={<FAStatusPill tone={historyError ? "warn" : curveRows.length >= 2 ? "info" : "warn"} dot={false}>{rateStatus}</FAStatusPill>} summary={copy.summary} condition={copy.condition} source={sourceText([...rates.map(fact => fact.source), history ? "市场监控历史" : null])} timeContext={[
    { label: "收益率观测日", value: curveDate, kind: "date" },
    { label: "历史结果生成时点", value: history?.generated_at, kind: "datetime" },
    { label: "研究截止", value: copy.asOf, kind: "datetime" },
  ]} unit="各分面原始单位" comparisonWindow={history?.timeframe ?? "未提供"} detail={rawDetail}>
    {historyLoading && history ? <p className="workbench-analysis-inline-warning">正在刷新宏观历史；当前图表保留上次读数。</p> : null}
    {historyError && !history ? <LoadingOrError loading={historyLoading} error={historyError} label="宏观历史" /> : null}
    {historyError && history ? <p className="workbench-analysis-inline-warning">宏观历史刷新失败；当前图表保留上次读数。</p> : null}
    <div className="workbench-rate-visuals">
      <section aria-label="同日美债收益率曲线">
        <div className="workbench-chart-subheading"><strong>名义收益率曲线</strong><span>{curveDate ? `${curveDate} · 同日线段` : rates.length ? "异日独立点 · 不连线" : "缺少有效读数"}</span></div>
        {rates.length ? <svg viewBox="0 0 520 150" className="workbench-analysis-svg workbench-analysis-svg--rate-curve" role="img" aria-label="2年、10年、30年收益率固定期限点图">
          <line x1="42" x2="500" y1="120" y2="120" className="workbench-axis-line" />
          <line x1="42" x2="42" y1="16" y2="120" className="workbench-axis-line" />
          <text x="4" y="20" className="workbench-axis-label">{numberText(max)}%</text><text x="4" y="122" className="workbench-axis-label">{numberText(min)}%</text>
          {curveGroups.map((group, index) => <polyline key={`curve-${index}`} fill="none" stroke="var(--chart-2, var(--brand))" strokeWidth="3" points={group.map(row => `${ratePointX(row.key)},${scaleY(row.value as number, min, min + span)}`).join(" ")} />)}
          {RATE_TENORS.map(tenor => <text key={tenor.key} x={tenor.x} y="140" textAnchor="middle" className="workbench-axis-label">{tenor.label}</text>)}
          {rates.map(row => { const cx = ratePointX(row.key); const cy = scaleY(row.value as number, min, min + span); return <ChartPoint key={row.key} label={`${row.label}：${numberText(row.value)}% · 观测 ${dateText(row.observed_at)} · 来源 ${goldSourceLabel(row.source)}`}><circle cx={cx} cy={cy} r="4" fill="var(--chart-2, var(--brand))" /><text x={cx} y={cy - 9} textAnchor="middle" className="workbench-value-label">{numberText(row.value)}%</text></ChartPoint>; })}
        </svg> : data ? <ChartEmpty message="US02Y、US10Y、US30Y 暂无有效读数。" detail="固定期限点图缺少可绘制数据；不把不同期限或日期挪位拼接。" /> : <WorkspaceRatesState workspaceLoading={workspaceLoading} workspaceError={workspaceError} />}
      </section>
      <section aria-label="美元、实际利率与通胀预期宏观分面">
        <div className="workbench-chart-subheading"><strong>宏观变化分面</strong><span>各系列独立刻度 · 缺口断开</span></div>
        {historyRows.length ? <div className="workbench-macro-facets">{macroFacets.map(series => {
          const { datedRows, segments, points } = series;
          if (!points.length) return <div className="workbench-macro-facet" key={series.key}><span>{series.label} · {series.unit}</span><ChartEmpty message="暂无历史读数" /></div>;
          const values = points.map(point => point.value), localMin = Math.min(...values), localMax = Math.max(...values);
          const first = Date.parse(datedRows[0].date), last = Date.parse(datedRows[datedRows.length - 1].date);
          const x = (date: string) => 42 + ((Date.parse(date) - first) / (last - first || 1)) * 208;
          return <div className="workbench-macro-facet" key={series.key}><div><span>{series.label} · {series.unit}</span><small>{points.length} 点{segments.length > 1 ? ` · ${segments.length} 段` : ""}</small></div><div className="workbench-macro-facet__plot"><div className="workbench-macro-facet__range" aria-label={`${series.label}范围`}><span>高 {numberText(localMax)}</span><span>低 {numberText(localMin)}</span></div><svg viewBox="0 0 270 76" className="workbench-analysis-svg" role="img" aria-label={`${series.label}独立刻度历史分面`}><line x1="4" x2="266" y1="64" y2="64" className="workbench-axis-line" />{segments.map((segment, index) => segment.length >= 2 ? <polyline key={`segment-${index}`} fill="none" stroke="var(--chart-4, var(--brand-cyan))" strokeWidth="2" points={segment.map(point => `${x(point.date)},${scaleY(point.value, localMin, localMax, 8, 64)}`).join(" ")} /> : <circle key={`point-${index}`} cx={x(segment[0].date)} cy={scaleY(segment[0].value, localMin, localMax, 8, 64)} r="4" fill="var(--chart-4, var(--brand-cyan))" />)}</svg></div></div>;
        })}{commonMacroDates.length ? <small className="workbench-macro-facets__footer">共同日期范围：{commonMacroDates[0].date} → {commonMacroDates[commonMacroDates.length - 1].date} · 各分面独立刻度，缺口断开</small> : null}</div> : historyLoading ? <div className="workbench-analysis-loading" role="status"><strong>宏观分面读取中</strong><span>正在读取美元、实际利率与通胀预期历史走势。</span></div> : <ChartEmpty message="历史分面尚未返回，当前读数不会补造走势。" />}
      </section>
    </div>
  </ChartFrame>;
}

function probabilityLabel(value: number | null | undefined): string {
  return value == null ? "—" : `${(value * 100).toFixed(1)}%`;
}

type ProbabilityState = { key: "below" | "at" | "above"; label: string; value: number | null };

function currentRangeProbabilities(meeting: WorkbenchFedWatchSnapshot["meetings"][number] | null): { states: ProbabilityState[]; total: number | null; valuesReady: boolean; complete: boolean; invalidTotal: boolean } {
  const states: ProbabilityState[] = [
    { key: "below", label: "低于当前区间", value: meeting?.prob_below_current_target ?? null },
    { key: "at", label: "等于当前区间", value: meeting?.prob_at_current_target ?? null },
    { key: "above", label: "高于当前区间", value: meeting?.prob_above_current_target ?? null },
  ];
  const completeValues = states.every(state => typeof state.value === "number" && Number.isFinite(state.value) && state.value >= 0 && state.value <= 1);
  const total = completeValues ? states.reduce((sum, state) => sum + (state.value as number), 0) : null;
  const invalidTotal = completeValues && total !== null && total > 1.001;
  return { states, total, valuesReady: completeValues && !invalidTotal, complete: completeValues && !invalidTotal && total !== null && Math.abs(total - 1) <= 0.001, invalidTotal };
}

function meetingFor(snapshot: WorkbenchFedWatchSnapshot | null, meetingDate: string | null): WorkbenchFedWatchSnapshot["meetings"][number] | null {
  if (!snapshot || !meetingDate) return null;
  return snapshot.meetings.find(meeting => meeting.meeting_date === meetingDate) ?? null;
}

function selectHistoricalSnapshot(items: WorkbenchFedWatchSnapshot[], latestAsOf: string | null, meetingDate: string | null, days: number, used: Set<string>): WorkbenchFedWatchSnapshot | null {
  if (!latestAsOf) return null;
  const latestTime = validResearchTimestamp(latestAsOf) ? Date.parse(latestAsOf) : NaN;
  if (!Number.isFinite(latestTime)) return null;
  const candidates = items.filter(item => item.as_of && !used.has(item.snapshot_id ?? item.as_of!) && meetingFor(item, meetingDate) && validResearchTimestamp(item.as_of));
  const target = latestTime - days * 86_400_000;
  const candidate = candidates.sort((a, b) => Math.abs(Date.parse(a.as_of!) - target) - Math.abs(Date.parse(b.as_of!) - target))[0];
  if (!candidate) return null;
  const tolerance = days === 1 ? 18 * 60 * 60 * 1000 : 36 * 60 * 60 * 1000;
  return Math.abs(Date.parse(candidate.as_of!) - target) <= tolerance ? candidate : null;
}

function PolicyProbabilityChart({ latest, history, loading, historyLoading, error, historyError, reviewOnly, topics }: {
  latest: WorkbenchFedWatchLatest | null;
  history: WorkbenchFedWatchSnapshot[] | null;
  loading: boolean;
  historyLoading: boolean;
  error: Error | null;
  historyError: Error | null;
  reviewOnly: boolean;
  topics: GoldResearchTopic[];
}) {
  const copy = topicCopy(topics, reviewOnly);
  const meetingDate = researchDate(latest?.next_meeting?.meeting_date);
  const snapshots: Array<{ label: string; snapshot: WorkbenchFedWatchSnapshot }> = [];
  if (latest && meetingDate && meetingFor(latest, meetingDate)) {
    const used = new Set<string>(latest.snapshot_id ? [latest.snapshot_id] : latest.as_of ? [latest.as_of] : []);
    snapshots.push({ label: "NOW", snapshot: latest });
    for (const [label, days] of [["1D", 1], ["1W", 7]] as const) {
      const snapshot = history ? selectHistoricalSnapshot(history, latest.as_of, meetingDate, days, used) : null;
      if (snapshot) {
        snapshots.push({ label, snapshot });
        used.add(snapshot.snapshot_id ?? snapshot.as_of ?? "");
      }
    }
  }
  const sourceHealth = latest?.source_health.status ?? "missing";
  const latestMeeting = meetingFor(latest, meetingDate);
  const latestProbability = currentRangeProbabilities(latestMeeting);
  const hasSourceError = Boolean(error || historyError);
  const statusTone: FAStatusTone = sourceHealth === "fresh" && !hasSourceError && latestProbability.complete ? "info" : "warn";
  const statusLabel = error && latest
    ? "刷新失败 · 使用上次快照"
    : error
      ? "刷新失败"
      : historyError
        ? "历史读取失败 · 当前快照"
        : sourceHealth === "fresh" && latestProbability.complete
          ? "有效快照"
          : sourceHealth === "stale"
            ? "历史快照"
            : latestProbability.complete ? "待核验" : "分布待核验";
  const rawDetail = <div className="workbench-analysis-detail__body"><p>概率使用已保存的“低于 / 等于 / 高于当前区间”汇总。分档只作依据，不另算汇总。没有同一会议的历史记录时，不补 1 日和 1 周变化。</p></div>;
  return <ChartFrame title="政策与通胀" subtitle="政策概率分布 · 各快照相对自身基准区间；不是单次加息/降息概率" status={<FAStatusPill tone={statusTone} dot={false}>{statusLabel}</FAStatusPill>} summary={copy.summary} condition={copy.condition} source="CME FedWatch" timeContext={[
    { label: "快照时点", value: latest?.as_of, kind: "datetime" },
    { label: "研究截止", value: copy.asOf, kind: "datetime" },
  ]} unit="概率：%" comparisonWindow="各快照独立时点" detail={rawDetail}>
    {loading && !latest ? <LoadingOrError loading={loading} error={error} label="政策概率" /> : null}
    {error && !latest ? <LoadingOrError loading={loading} error={error} label="政策概率" /> : null}
    {historyLoading && !history ? <LoadingOrError loading={historyLoading} error={historyError} label="历史概率" /> : null}
    {historyError ? <p className="workbench-analysis-inline-warning">历史概率读取失败；{history ? "保留上次历史快照。" : "当前快照仍可查看。"}</p> : null}
    {snapshots.length ? <div className="workbench-policy-bars"><div className="workbench-policy-meeting-meta"><span>同一会议：{meetingDate ?? "未提供"}</span></div><div className="workbench-policy-stack-legend" aria-label="政策概率图例"><span><i className="workbench-policy-swatch workbench-policy-swatch--below" />低于当前区间</span><span><i className="workbench-policy-swatch workbench-policy-swatch--at" />等于当前区间</span><span><i className="workbench-policy-swatch workbench-policy-swatch--above" />高于当前区间</span><span><i className="workbench-policy-swatch workbench-policy-swatch--gap" />未归一缺口</span></div><div className="workbench-policy-axis" aria-label="概率百分比刻度"><span>0%</span><span>50%</span><span>100%</span></div>{snapshots.map(({ label, snapshot }) => {
      const meeting = meetingFor(snapshot, meetingDate);
      const summary = currentRangeProbabilities(meeting);
      const totalPercent = summary.total === null ? null : summary.total * 100;
      const gapPercent = totalPercent === null ? null : Math.max(0, 100 - totalPercent);
      return <section key={`${label}-${snapshot.snapshot_id ?? snapshot.as_of}`} className="workbench-policy-snapshot"><div className="workbench-policy-snapshot__meta"><strong>{label}</strong><span>{compactBeijingMinute(snapshot.as_of)} · 基准区间：{targetRangeText(snapshot)}</span><div className="workbench-policy-snapshot__values">{summary.states.map(state => <span className={`workbench-policy-value workbench-policy-value--${state.key}`} key={state.key}>{state.key === "below" ? "低" : state.key === "at" ? "平" : "高"} {probabilityLabel(state.value)}</span>)}</div></div>{summary.valuesReady ? <><div className="workbench-policy-stack" role="img" aria-label={`${label} ${meeting?.meeting_date ?? "会议"}低于、等于、高于当前基准区间概率；${summary.complete ? "合计100%" : `合计${probabilityLabel(summary.total)}，${gapPercent && gapPercent > 0 ? `缺口${gapPercent.toFixed(1)}%` : "未归一"}`}`}>
        {summary.states.map(state => <span className={`workbench-policy-segment workbench-policy-segment--${state.key}`} key={state.key} style={{ "--segment-width": `${Math.min(100, Math.max(0, (state.value as number) * 100))}%` } as CSSProperties} />)}
        {gapPercent !== null && gapPercent > 0.05 ? <span className="workbench-policy-segment workbench-policy-segment--gap" style={{ "--segment-width": `${gapPercent}%` } as CSSProperties} /> : null}
      </div>{!summary.complete ? <small className="workbench-policy-snapshot__note">合计 {probabilityLabel(summary.total)} · {gapPercent && gapPercent > 0 ? `保留 ${gapPercent.toFixed(1)}% 缺口，未归一` : "概率未归一"}</small> : null}</> : <div className="workbench-policy-row-empty">{summary.invalidTotal ? "汇总超过 100% · 待核验，不绘制堆叠" : "概率汇总资料暂缺 · 暂不绘制"}</div>}</section>;
    })}</div> : <ChartEmpty message="尚无可核验的未来会议概率。" detail="保留其他宏观板块；不从期望利率反推概率分布。" />}
  </ChartFrame>;
}

function cmeVersionLabel(value: CMEOptionsDecisionResponse["data_quality"]["cme_status"]): string {
  const values = (Array.isArray(value) ? value : [value])
    .map(item => text(item))
    .filter(Boolean);
  return Array.from(new Set(values)).join(" / ") || "未提供";
}

function optionsMeta(data: CMEOptionsDecisionResponse | null): { coordinate: string; tradeDate: string | null; version: string; basis: string; source: string } {
  const sources = data?.source_refs
    .map(ref => text(ref.name) || text(ref.source_ref))
    .filter(Boolean) ?? [];
  const firstSource = sources[0];
  const sourceLabel = firstSource && firstSource.length <= 80 && !/^(?:https?:|database:|\/)/i.test(firstSource)
    ? firstSource : "已提供来源记录";
  return {
    coordinate: text(data?.price_context.structure_coordinate_space) || "未提供",
    tradeDate: verifiedTradeDate(data?.meta.current_trade_date),
    version: cmeVersionLabel(data?.data_quality?.cme_status ?? null),
    basis: text(data?.price_context.basis_status),
    source: sources.length ? `${sourceLabel} · ${sources.length} 条来源记录，详见原始依据` : "来源未提供",
  };
}

function basisLabel(value: string): string {
  const labels: Record<string, string> = {
    validated: "基差已验证",
    unvalidated: "基差尚未验证",
    reference: "基差仅作参考",
    unavailable: "基差不可用",
  };
  return labels[value] ?? (value || "基差未提供");
}

function verifiedTradeDate(value: string | null | undefined): string | null {
  return researchDate(value);
}

export function cmeDeltaComparisonReady(data: CMEOptionsDecisionResponse | null): boolean {
  const current = verifiedTradeDate(data?.meta.current_trade_date);
  const previous = verifiedTradeDate(data?.meta.previous_trade_date);
  return Boolean(
    data
      && data.status !== "unavailable"
      && data.meta.comparison_status === "available"
      && data.oi_change_rankings.comparison_status === "available"
      && current
      && previous
      && current !== previous,
  );
}

function dominantSideLabel(value: string | null | undefined): string {
  const normalized = text(value).toLowerCase();
  if (normalized === "call" || normalized === "call_dominant") return "Call占优";
  if (normalized === "put" || normalized === "put_dominant") return "Put占优";
  if (normalized === "balanced" || normalized === "equal" || normalized === "neutral") return "均衡";
  return "未提供";
}

type CmeOiChangeSide = "increase" | "decrease" | "neutral";
export type SelectedCmeOiChange = CMEOptionsDecisionOiChange & { side: CmeOiChangeSide };
export type CmeOiChangeSelection = {
  increases: SelectedCmeOiChange[];
  decreases: SelectedCmeOiChange[];
  neutral: SelectedCmeOiChange[];
  availableCount: number;
  displayedCount: number;
  omittedCount: number;
};

const CME_OI_CHANGE_DISPLAY_LIMIT = 10;

function parseExpirySortKey(expiry: string | null | undefined): number {
  if (!expiry) return 999999;
  const match = expiry.trim().match(/^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})$/i);
  if (match) {
    const monthMap: Record<string, number> = {
      JAN: 1, FEB: 2, MAR: 3, APR: 4, MAY: 5, JUN: 6,
      JUL: 7, AUG: 8, SEP: 9, OCT: 10, NOV: 11, DEC: 12,
    };
    const year = 2000 + Number(match[2]);
    const month = monthMap[match[1].toUpperCase()] ?? 12;
    return year * 100 + month;
  }
  const dateMatch = expiry.trim().match(/^(\d{4})[-/]?(\d{2})/);
  if (dateMatch) {
    return Number(dateMatch[1]) * 100 + Number(dateMatch[2]);
  }
  return 999999;
}

export function cmeGcReferencePrice(data: CMEOptionsDecisionResponse | null): number | null {
  const prices = data?.price_context;
  if (!prices) return null;
  // Never compare GC strikes to unconverted XAUUSD spot.
  if (
    prices.basis_status === "validated" &&
    prices.live_price_status === "fresh" &&
    prices.gc_equivalent_p0 !== null &&
    prices.gc_equivalent_p0 !== undefined &&
    Number.isFinite(prices.gc_equivalent_p0) &&
    prices.gc_equivalent_p0 > 0
  ) {
    return prices.gc_equivalent_p0;
  }
  if (prices.report_p0 !== null && Number.isFinite(prices.report_p0) && prices.report_p0 > 0) {
    return prices.report_p0;
  }
  return null;
}

// Display window only, consistent with the existing nearby OI scope (±6%).
// This does not recalculate OI, GEX, rankings or any trading condition.
type CmePriceWindow = { center: number; lower: number; upper: number };
export function cmeNearbyPriceWindow(data: CMEOptionsDecisionResponse | null): CmePriceWindow | null {
  const center = cmeGcReferencePrice(data);
  return center === null ? null : { center, lower: center * 0.94, upper: center * 1.06 };
}

function insideCmeWindow(value: number | null, window: CmePriceWindow | null): boolean {
  return value !== null && Number.isFinite(value) && window !== null && value >= window.lower && value <= window.upper;
}

function cmeOiChangeKey(row: CMEOptionsDecisionOiChange): string {
  return `${text(row.expiry).toUpperCase()}|${row.strike ?? "—"}|${text(row.option_type).toUpperCase()}`;
}

function validCmeOiChange(row: CMEOptionsDecisionOiChange): boolean {
  return row.strike !== null && Number.isFinite(row.strike) && row.delta !== null && Number.isFinite(row.delta);
}

export function selectCmeOiChanges(
  data: CMEOptionsDecisionResponse | null,
  limit = CME_OI_CHANGE_DISPLAY_LIMIT,
  expiryFilter: string | null = null,
  priceWindow?: CmePriceWindow | null,
): CmeOiChangeSelection {
  if (!cmeDeltaComparisonReady(data)) {
    return { increases: [], decreases: [], neutral: [], availableCount: 0, displayedCount: 0, omittedCount: 0 };
  }
  const uniqueRows = new Map<string, CMEOptionsDecisionOiChange>();
  for (const row of [...(data?.oi_change_rankings.largest_increases ?? []), ...(data?.oi_change_rankings.largest_decreases ?? [])]) {
    if (!validCmeOiChange(row)) continue;
    if (expiryFilter !== null && row.expiry !== expiryFilter) continue;
    if (priceWindow !== undefined && !insideCmeWindow(row.strike, priceWindow)) continue;
    uniqueRows.set(cmeOiChangeKey(row), uniqueRows.get(cmeOiChangeKey(row)) ?? row);
  }
  const rows = [...uniqueRows.values()];
  const sortByDelta = (left: CMEOptionsDecisionOiChange, right: CMEOptionsDecisionOiChange) => {
    const delta = (right.delta as number) - (left.delta as number);
    return delta || cmeOiChangeKey(left).localeCompare(cmeOiChangeKey(right));
  };
  const sortByDecrease = (left: CMEOptionsDecisionOiChange, right: CMEOptionsDecisionOiChange) => {
    const delta = (left.delta as number) - (right.delta as number);
    return delta || cmeOiChangeKey(left).localeCompare(cmeOiChangeKey(right));
  };
  const safeLimit = Math.max(0, Math.floor(limit));
  const increases = rows.filter(row => (row.delta as number) > 0).sort(sortByDelta).slice(0, safeLimit).map(row => ({ ...row, side: "increase" as const }));
  const decreases = rows.filter(row => (row.delta as number) < 0).sort(sortByDecrease).slice(0, safeLimit).map(row => ({ ...row, side: "decrease" as const }));
  const neutral = rows.filter(row => (row.delta as number) === 0).sort((left, right) => cmeOiChangeKey(left).localeCompare(cmeOiChangeKey(right))).slice(0, safeLimit).map(row => ({ ...row, side: "neutral" as const }));
  const displayedCount = increases.length + decreases.length + neutral.length;
  return {
    increases,
    decreases,
    neutral,
    availableCount: rows.length,
    displayedCount,
    omittedCount: Math.max(0, rows.length - displayedCount),
  };
}

export function OptionsChart({ data, loading, error, reviewOnly, topics }: { data: CMEOptionsDecisionResponse | null; loading: boolean; error: Error | null; reviewOnly: boolean; topics: GoldResearchTopic[] }) {
  const [tab, setTab] = useState<"oi" | "delta" | "gex">("oi");
  const [deltaLimit, setDeltaLimit] = useState<number>(3);
  const [deltaTypeFilter, setDeltaTypeFilter] = useState<"ALL" | "CALL" | "PUT">("ALL");
  const [selectedExpiry, setSelectedExpiry] = useState<string>("");
  const meta = optionsMeta(data);
  const copy = topicCopy(topics, reviewOnly);
  const priceWindow = cmeNearbyPriceWindow(data);
  const liveReference = data?.price_context.basis_status === "validated"
    && data.price_context.live_price_status === "fresh"
    && priceWindow?.center === data.price_context.gc_equivalent_p0;
  const referenceLabel = liveReference ? "实时 GC 等价值" : "报告参考价";
  const referenceTime = liveReference ? data?.price_context.live_p0_timestamp : data?.price_context.report_p0_timestamp;
  const candidateLevels = [...(data?.nearby_large_oi_levels ?? []), ...(data?.large_oi_levels ?? [])]
    .filter((level, index, rows) => rows.findIndex(item => item.expiry === level.expiry && item.strike === level.strike) === index);

  const comparisonReady = cmeDeltaComparisonReady(data);

  // Available expiries strictly capped to nearest 2 contract months for homepage
  const availableExpiries = useMemo(() => {
    const list: string[] = [];
    for (const item of data?.oi_by_expiry ?? []) {
      if (item.expiry && !list.includes(item.expiry)) list.push(item.expiry);
    }
    for (const item of candidateLevels) {
      if (item.expiry && !list.includes(item.expiry)) list.push(item.expiry);
    }
    for (const item of [...(data?.oi_change_rankings?.largest_increases ?? []), ...(data?.oi_change_rankings?.largest_decreases ?? [])]) {
      if (item.expiry && !list.includes(item.expiry)) list.push(item.expiry);
    }
    return list
      .sort((left, right) => parseExpirySortKey(left) - parseExpirySortKey(right) || left.localeCompare(right))
      .slice(0, 2);
  }, [data, candidateLevels]);

  const activeExpiry = useMemo(() => {
    if (selectedExpiry && availableExpiries.includes(selectedExpiry)) {
      return selectedExpiry;
    }
    const withLevels = availableExpiries.find(exp => candidateLevels.some(lvl => lvl.expiry === exp && insideCmeWindow(lvl.strike, priceWindow)));
    return withLevels ?? availableExpiries[0] ?? "";
  }, [selectedExpiry, availableExpiries, candidateLevels, priceWindow]);

  // Filter candidateLevels by activeExpiry for OI view strictly without cross-month fallback
  const filteredCandidateLevels = useMemo(() => {
    if (!activeExpiry) {
      return candidateLevels.filter(lvl => !lvl.expiry || availableExpiries.includes(lvl.expiry));
    }
    return candidateLevels.filter(lvl => lvl.expiry === activeExpiry);
  }, [candidateLevels, activeExpiry, availableExpiries]);

  const availableLevels = filteredCandidateLevels.filter(level => insideCmeWindow(level.strike, priceWindow) && (level.call_oi !== null || level.put_oi !== null || level.total_oi !== null));
  const levels = availableLevels.slice(0, 3);

  // Filter changes by activeExpiry for ΔOI view
  const currentExpiryFilter = activeExpiry || null;
  const changeSelection = selectCmeOiChanges(data, CME_OI_CHANGE_DISPLAY_LIMIT, currentExpiryFilter, priceWindow);
  const changes = [...changeSelection.increases, ...changeSelection.decreases, ...changeSelection.neutral];

  const profile = data?.gamma_profile;
  const profileGridCompatible = Boolean(profile && profile.price_grid.length === profile.net_gex_values.length);
  const nearbyProfileSegments = profile && priceWindow
    ? pairedFiniteSegments(profile.price_grid, profile.net_gex_values, (point) => insideCmeWindow(point.x, priceWindow))
    : [];
  const nearbyProfile = nearbyProfileSegments.flat();
  const rawDetail = <div className="workbench-analysis-detail__body"><p>首页图表仅展示 GC 价格基准 ±6% 内的已提供数据；缺少可用实时 GC 等价值时使用报告参考价，不将历史参考价称为现价。OI 保留区间内原始顺序前3个；ΔOI 在价格和月份筛选后按原值排序；GEX 仅裁剪价格网格，不重算模型。下列审计数据保留未筛选响应，不代表完整期权链。</p><pre>{JSON.stringify({ meta, response_meta: data?.meta ?? null, price_context: data?.price_context ?? null, data_quality: data?.data_quality ?? null, large_oi_levels: data?.large_oi_levels ?? [], nearby_large_oi_levels: data?.nearby_large_oi_levels ?? [], oi_by_expiry: data?.oi_by_expiry ?? [], oi_change_rankings: data?.oi_change_rankings ?? null, gamma_summary: data?.gamma_summary ?? null, gamma_profile: data?.gamma_profile ?? null, source_refs: data?.source_refs ?? [], artifact_refs: data?.artifact_refs ?? [] }, null, 2)}</pre></div>;

  const currentExpiryMetric = useMemo(() => {
    if (!activeExpiry) return null;
    return data?.oi_by_expiry?.find(item => item.expiry === activeExpiry) ?? null;
  }, [data, activeExpiry]);

  const renderExpirySummary = () => {
    if (tab === "gex" || !currentExpiryMetric) return null;
    const { expiry, total, call, put } = currentExpiryMetric;

    return (
      <div className="workbench-expiry-summary-card">
        <div className="workbench-expiry-summary-card__head">
          <strong className="workbench-expiry-title">{expiry}</strong>
          <span className="workbench-expiry-badge">整月汇总 · 未按价格筛选</span>
          <span className="workbench-expiry-metric">
            总持仓: <b>{numberText(total?.current, 0)}</b> 手
            {total?.delta !== null && total?.delta !== undefined ? (
              <small className={total.delta < 0 ? "is-negative" : "is-positive"}>
                ({total.delta > 0 ? "+" : ""}{numberText(total.delta, 0)} 手{total.pct_change !== null && total.pct_change !== undefined ? ` · ${total.pct_change > 0 ? "+" : ""}${(total.pct_change).toFixed(2)}%` : ""})
              </small>
            ) : null}
          </span>
        </div>
        <div className="workbench-expiry-summary-card__sub">
          <span>看涨 Call: <b>{numberText(call?.current, 0)}</b> 手 {call?.delta !== null && call?.delta !== undefined ? <small className={call.delta < 0 ? "is-negative" : "is-positive"}>({call.delta > 0 ? "+" : ""}{numberText(call.delta, 0)})</small> : null}</span>
          <span>看跌 Put: <b>{numberText(put?.current, 0)}</b> 手 {put?.delta !== null && put?.delta !== undefined ? <small className={put.delta < 0 ? "is-negative" : "is-positive"}>({put.delta > 0 ? "+" : ""}{numberText(put.delta, 0)})</small> : null}</span>
        </div>
      </div>
    );
  };

  const renderExpirySelector = () => {
    if (tab === "gex" || availableExpiries.length <= 1) return null;
    return (
      <div className="workbench-expiry-selector-row">
        <span className="workbench-expiry-selector-label">到期月份：</span>
        <div className="workbench-segmented workbench-segmented--mini" role="tablist" aria-label="选择期权到期月份">
          {availableExpiries.map(exp => (
            <button
              type="button"
              role="tab"
              aria-selected={activeExpiry === exp}
              className={activeExpiry === exp ? "is-active" : ""}
              onClick={() => setSelectedExpiry(exp)}
              key={exp}
            >
              {exp}
            </button>
          ))}
        </div>
      </div>
    );
  };

  const renderOi = () => {
    if (!levels.length) {
      const message = activeExpiry === "ALL"
        ? "尚无重点行权价 OI 数据。"
        : `所选到期月份（${activeExpiry}）尚无重点行权价 OI 数据。`;
      const detail = "所选月份在价格基准 ±6% 内没有已提供的持仓数据；不回退到远端行权价或其他月份。";
      return <ChartEmpty message={message} detail={detail} />;
    }
    const max = Math.max(1, ...levels.flatMap(level => [level.call_oi, level.put_oi, level.call_oi === null && level.put_oi === null ? level.total_oi : null].filter((value): value is number => value !== null)));
    const bar = (label: string, value: number | null, tone: "call" | "put" | "total") => {
      if (value === null) {
        return <div className={`workbench-option-missing workbench-option-missing--${tone}`}><span>{label} —</span></div>;
      }
      const pct = Math.max(0, Math.min(100, (value / max) * 100));
      return (
        <div className={`workbench-option-bar-row workbench-option-bar-row--${tone}`}>
          <span className="workbench-option-bar-text">{label} {numberText(value, 0)}</span>
          <span className="workbench-option-bar-track">
            <i className={`workbench-option-bar workbench-option-bar--${tone}`} style={{ "--bar-width": `${pct.toFixed(1)}%` } as CSSProperties} />
          </span>
        </div>
      );
    };
    const expiryTitle = activeExpiry ? `${activeExpiry} 合约` : "到期合约";
    const hasExpiryFilter = availableExpiries.length > 1 && Boolean(activeExpiry);
    return <div className="workbench-option-bars workbench-option-bars--butterfly">
      <div className="workbench-chart-subheading">
        <strong>{expiryTitle} · 持仓集中区</strong>
        <span>行权价单位：USD/oz</span>
      </div>
      <div className="workbench-option-butterfly-head" aria-hidden="true">
        <span className="is-call">← 看涨 Call</span>
        <span className="is-strike">行权价</span>
        <span className="is-put">看跌 Put →</span>
      </div>
      {levels.map(level => <div className="workbench-option-row" key={`${level.expiry}-${level.strike}`}>
        <div className="workbench-option-butterfly-side workbench-option-butterfly-side--call">
          {bar("Call", level.call_oi, "call")}
        </div>
        <div className="workbench-option-row__label">
          <strong className="workbench-option-strike">{numberText(level.strike)} <small>USD/oz</small></strong>
          <span>{!hasExpiryFilter && level.expiry ? `${level.expiry} · ` : ""}{dominantSideLabel(level.dominant_side)}</span>
        </div>
        <div className="workbench-option-butterfly-side workbench-option-butterfly-side--put">
          {bar("Put", level.put_oi, "put")}
        </div>
        {level.call_oi === null && level.put_oi === null && level.total_oi !== null ? (
          <div className="workbench-option-butterfly-total">
            {bar("总 OI", level.total_oi, "total")}
          </div>
        ) : null}
      </div>)}
    </div>;
  };

  const renderDelta = () => {
    if (!comparisonReady) return <ChartEmpty message="尚无可核验的 ΔOI 对比。" detail="需要不同的当前/前一交易日以及可用比较状态；不绘制变化柱。" />;
    if (!changes.length) return <ChartEmpty message="当前月份筛选下尚无可比 ΔOI 排名。" detail="价格基准 ±6% 内没有已提供的可比排名；不使用远端、其他月份或月份未知记录补齐。" />;

    const filterRow = (row: SelectedCmeOiChange) => {
      if (deltaTypeFilter === "ALL") return true;
      return (row.option_type ?? "").toUpperCase() === deltaTypeFilter;
    };
    const filteredIncreases = changeSelection.increases.filter(filterRow);
    const filteredDecreases = changeSelection.decreases.filter(filterRow);
    const filteredNeutral = changeSelection.neutral.filter(filterRow);

    const callCount = changeSelection.increases.filter(r => (r.option_type ?? "").toUpperCase() === "CALL").length + changeSelection.decreases.filter(r => (r.option_type ?? "").toUpperCase() === "CALL").length;
    const putCount = changeSelection.increases.filter(r => (r.option_type ?? "").toUpperCase() === "PUT").length + changeSelection.decreases.filter(r => (r.option_type ?? "").toUpperCase() === "PUT").length;
    const currentTotalCount = filteredIncreases.length + filteredDecreases.length + filteredNeutral.length;

    const hasMoreThan3 = filteredIncreases.length > 3 || filteredDecreases.length > 3 || filteredNeutral.length > 3;
    const limit = deltaLimit;
    const displayedIncreases = filteredIncreases.slice(0, limit);
    const displayedDecreases = filteredDecreases.slice(0, limit);
    const displayedNeutral = filteredNeutral.slice(0, limit);
    const max = Math.max(1, ...changes.map(row => Math.abs(row.delta as number)));

    const expiryHeaderName = activeExpiry === "ALL" ? "全部月份" : `${activeExpiry} 合约`;

    const renderSide = (label: string, rows: SelectedCmeOiChange[]) => rows.length ? <section key={label}>
      <div className="workbench-chart-subheading">
        <strong>{label} ({expiryHeaderName})</strong>
        <span>行权价 (USD/oz)</span>
      </div>
      <div className="workbench-option-bars">
        {rows.map(row => <div className="workbench-option-row" key={`${cmeOiChangeKey(row)}-${row.side}`}>
          <div className="workbench-option-row__label">
            <strong className="workbench-option-strike">{numberText(row.strike)}</strong>
            <span className={`workbench-option-type-pill is-${row.option_type.toLowerCase()}`}>
              {row.option_type}
              {activeExpiry === "ALL" && row.expiry ? <em className="workbench-option-expiry-tag">{row.expiry}</em> : null}
            </span>
          </div>
          {row.side === "neutral" ? (
            <div className="workbench-option-comparison-meta">0 手 · 中性变化</div>
          ) : (
            <div className={`workbench-diverging-bar ${(row.delta as number) < 0 ? "is-negative" : "is-positive"}`}>
              <div className="workbench-diverging-bar__track">
                <i className={`workbench-diverging-bar__fill ${(row.delta as number) < 0 ? "is-negative" : "is-positive"}`} style={{ "--bar-width": `${Math.abs(row.delta as number) / max * 100}%` } as CSSProperties} />
              </div>
              <small className={(row.delta as number) < 0 ? "is-negative" : "is-positive"}>
                {(row.delta as number) > 0 ? "+" : ""}{numberText(row.delta, 0)} 手
              </small>
            </div>
          )}
        </div>)}
      </div>
    </section> : null;

    return <>
      <div className="workbench-option-filter-row">
        <div className="workbench-segmented workbench-segmented--mini" role="tablist" aria-label="期权类型切换">
          <button type="button" role="tab" aria-selected={deltaTypeFilter === "ALL"} className={deltaTypeFilter === "ALL" ? "is-active" : ""} onClick={() => setDeltaTypeFilter("ALL")}>全部 ({changeSelection.availableCount})</button>
          <button type="button" role="tab" aria-selected={deltaTypeFilter === "CALL"} className={deltaTypeFilter === "CALL" ? "is-active" : ""} onClick={() => setDeltaTypeFilter("CALL")}>看涨 Call ({callCount})</button>
          <button type="button" role="tab" aria-selected={deltaTypeFilter === "PUT"} className={deltaTypeFilter === "PUT" ? "is-active" : ""} onClick={() => setDeltaTypeFilter("PUT")}>看跌 Put ({putCount})</button>
        </div>
      </div>
      <p className="workbench-option-comparison-meta">当前交易日：{verifiedTradeDate(data?.meta.current_trade_date) ?? "—"} · 前一交易日：{verifiedTradeDate(data?.meta.previous_trade_date) ?? "—"} · 当前展现：{expiryHeaderName} · 行权价单位：USD/oz · 口径：已存排名，非完整期权链 · 已展示增仓 {displayedIncreases.length} 条、减仓 {displayedDecreases.length} 条、零变化 {displayedNeutral.length} 条（筛选后共 {currentTotalCount} 条）</p>
      {renderSide(`增仓 Top ${displayedIncreases.length}`, displayedIncreases)}
      {renderSide(`减仓 Top ${displayedDecreases.length}`, displayedDecreases)}
      {displayedNeutral.length ? renderSide("零变化（中性）", displayedNeutral) : null}
      {hasMoreThan3 ? (
        <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 4 }}>
          <button
            type="button"
            className="gold-text-button"
            style={{ fontSize: "var(--type-label)", cursor: "pointer", padding: "2px 4px" }}
            onClick={() => setDeltaLimit(limit === 3 ? 10 : 3)}
          >
            {limit === 3 ? "展开至每类最多 10 条 ↓" : "收起至每类最多 3 条 ↑"}
          </button>
        </div>
      ) : null}
    </>;
  };
  const renderGex = () => {
    if (!profile) return <ChartEmpty message="尚无可绘制 GEX 分布曲线。" detail={data?.gamma_summary.net_gex !== null && data?.gamma_summary.net_gex !== undefined ? `仅提供汇总净 GEX：${numberText(data.gamma_summary.net_gex)}（模型单位）。` : "缺少 price_grid 与 net_gex_values 配对序列。"} />;
    if (!profileGridCompatible) return <ChartEmpty message="尚无可绘制 GEX 分布曲线。" detail="price_grid 与 net_gex_values 长度不一致；不重新配对或连接。" />;
    if (!nearbyProfile.length) return <ChartEmpty message="附近范围内没有同下标配对的 GEX 网格点。" detail="不扩展到远端价格，不补零，也不插值生成模型数据。" />;
    const xs = nearbyProfile.map(point => point.x), ys = nearbyProfile.map(point => point.y), minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const x = (value: number) => scaleLinear(value, [minX, maxX], [42, 292]);
    const y = (value: number) => scaleY(value, minY, maxY, 12, 76);
    const yTicks = minY === maxY
      ? [{ value: minY, position: y(minY) }]
      : [{ value: maxY, position: 12 }, { value: minY, position: 76 }];
    const tickIndices = [0, Math.floor(xs.length / 2), xs.length - 1]
      .filter((value, index, values) => values.indexOf(value) === index);
    return <svg viewBox="0 0 300 100" className="analysis-chart-svg workbench-analysis-svg workbench-analysis-svg--gex" role="img" aria-label="GEX profile模型分布"><line x1="42" x2="292" y1="80" y2="80" className="workbench-axis-line" /><line x1="42" x2="42" y1="12" y2="80" className="workbench-axis-line" />{yTicks.map(tick => <text data-gex-y-tick={tick.value} key={tick.value} x="2" y={tick.position + 4} className="workbench-axis-label">{numberText(tick.value)}</text>)}{nearbyProfileSegments.filter(segment => segment.length >= 2).map(segment => <polyline data-gex-segment key={`segment-${segment[0].index}`} fill="none" stroke="var(--chart-5, var(--brand-purple))" strokeWidth="2.5" points={segment.map(point => `${x(point.x)},${y(point.y)}`).join(" ")} />)}{nearbyProfile.map(point => <ChartPoint key={`${point.index}-${point.x}`} label={`GC ${numberText(point.x)} USD/oz：净 GEX ${numberText(point.y)}（模型单位未提供）`}><circle data-gex-point={point.index} cx={x(point.x)} cy={y(point.y)} r="4" fill={point.y === 0 ? "var(--fg-4)" : point.y > 0 ? "var(--up)" : "var(--down)"} /></ChartPoint>)}{tickIndices.map((index, tickPosition) => <text key={index} x={x(xs[index])} y="96" textAnchor={tickPosition === 0 ? "start" : tickPosition === tickIndices.length - 1 ? "end" : "middle"} className="workbench-axis-label" aria-label={`${numberText(xs[index])} USD/oz`}>{numberText(xs[index])}</text>)}</svg>;
  };
  const optionsStatus = error && data
    ? "刷新失败 · 使用上次结构"
    : loading && data
      ? "正在刷新 · 上次结构"
      : data?.status === "available" ? "已读取" : data?.status === "partial" ? "部分可用" : "待核验";
  return <ChartFrame title="CME 期权结构" subtitle={`重点行权价 OI / ΔOI / GEX · ${meta.coordinate}`} status={<FAStatusPill tone={error || data?.status !== "available" ? "warn" : "info"} dot={false}>{optionsStatus}</FAStatusPill>} summary={copy.summary} condition={copy.condition} source={meta.source} timeContext={[
    { label: "交易日", value: meta.tradeDate, kind: "date" },
    { label: "研究截止", value: copy.asOf, kind: "datetime" },
  ]} unit="OI / ΔOI：手；GEX：模型单位未提供；价格：USD/oz" comparisonWindow={comparisonReady ? `${verifiedTradeDate(data?.meta.previous_trade_date)} → ${verifiedTradeDate(data?.meta.current_trade_date)}` : "未提供"} detail={rawDetail}>
    {loading && !data ? <LoadingOrError loading={loading} error={error} label="CME 期权结构" /> : null}
    {error && !data ? <LoadingOrError loading={loading} error={error} label="CME 期权结构" /> : null}
    {loading && data ? <p className="workbench-analysis-inline-warning">正在刷新 CME 结构；当前图表保留上次读数。</p> : null}
    {error && data ? <p className="workbench-analysis-inline-warning">CME 结构刷新失败；当前图表保留上次读数。</p> : null}
    <div className="workbench-option-meta"><span>坐标：{meta.coordinate}</span><span>交易日：{meta.tradeDate ?? "—"}</span><span>版本：{meta.version}</span><span>基差：{basisLabel(meta.basis)}</span></div>
    {priceWindow ? <p className="workbench-option-comparison-meta" data-cme-price-window>仅展示{referenceLabel} {numberText(priceWindow.center)} ±6%：{numberText(priceWindow.lower)}–{numberText(priceWindow.upper)} USD/oz · {dateText(referenceTime)}{liveReference ? "" : " · 非实时价格"}</p> : null}
    <div className="workbench-segmented" role="tablist" aria-label="期权统计口径">{(["oi", "delta", "gex"] as const).map(value => <button type="button" role="tab" aria-selected={tab === value} className={tab === value ? "is-active" : ""} disabled={value === "delta" && !comparisonReady} title={value === "delta" && !comparisonReady ? "缺少可核验的前后交易日比较" : undefined} onClick={() => setTab(value)} key={value}>{value === "oi" ? "OI" : value === "delta" ? "ΔOI" : "GEX"}</button>)}</div>
    {renderExpirySelector()}
    {renderExpirySummary()}
    <div className="workbench-option-chart">{!priceWindow ? <ChartEmpty message="价格基准缺失，暂不能显示附近范围。" detail="需要有效报告参考价或已验证的实时 GC 等价值；不使用未经基差验证的 XAUUSD 现货筛选。" /> : tab === "oi" ? renderOi() : tab === "delta" ? renderDelta() : renderGex()}</div>
    {tab === "oi" && priceWindow ? <small>显示当前月份、价格基准 ±6% 内已提供的前 {levels.length} 条，不代表完整期权链。</small> : null}
    {tab === "delta" && changeSelection.omittedCount > 0 ? <small>每类最多展示 10 条；其余 {changeSelection.omittedCount} 条已提供记录见原始依据。</small> : null}
  </ChartFrame>;
}

function FlowSparkHistogram({ history }: { history: WorkbenchEvidenceState["history"] }) {
  const points = holdingsPoints(history.data);
  if (points.length < 2) return null;
  const deltas = points.slice(1).map((p, i) => ({
    date: p.date,
    delta: +(p.value - points[i].value).toFixed(2),
    isLatest: i === points.length - 2,
  }));
  const maxAbs = Math.max(1, ...deltas.map(d => Math.abs(d.delta)));
  const w = 320;
  const h = 38;
  const zeroY = 19;
  const pad = 8;
  const plotW = w - pad * 2;
  const slotW = plotW / deltas.length;
  const barW = Math.min(14, Math.max(6, Math.round(slotW * 0.55)));
  const maxBarH = 15;

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="workbench-analysis-svg workbench-flow-spark-svg" role="img" aria-label="SPDR 历次增减仓微图">
      <line x1={pad} x2={w - pad} y1={zeroY} y2={zeroY} stroke="var(--border-strong, rgba(255,255,255,0.2))" strokeWidth="1" />
      {deltas.map((d, i) => {
        const cx = Math.round(pad + i * slotW + slotW / 2);
        const bx = Math.round(cx - barW / 2);
        const isUp = d.delta > 0;
        const isDown = d.delta < 0;
        const barH = Math.max(2, Math.round((Math.abs(d.delta) / maxAbs) * maxBarH));
        const barY = isUp ? zeroY - barH : zeroY;
        const color = isUp ? "var(--up)" : isDown ? "var(--down)" : "var(--brand-cyan)";
        return (
          <g key={d.date}>
            {d.isLatest ? (
              <rect x={bx - 2} y={barY - 2} width={barW + 4} height={barH + 4} rx="2" fill="none" stroke={color} strokeWidth="1" strokeDasharray="1,1" />
            ) : null}
            <rect x={bx} y={barY} width={barW} height={barH} rx="1.5" fill={color} opacity={d.isLatest ? "1" : "0.78"}>
              <title>{`${d.date}: ${isUp ? "+" : ""}${d.delta} 吨`}</title>
            </rect>
          </g>
        );
      })}
    </svg>
  );
}

function PositioningChangeChart({ data, reviewOnly, topics, workspaceLoading, workspaceError, history }: { data: GoldWorkspace | null; reviewOnly: boolean; topics: GoldResearchTopic[]; workspaceLoading: boolean; workspaceError: Error | null; history: WorkbenchEvidenceState["history"] }) {
  const [tab, setTab] = useState<"overview" | "spdr" | "cftc">("overview");
  const etfRows = factByKeys(data, ["GLD_HOLDINGS", "ETF_GOLD_HOLDINGS"]);
  const cftcRows = factByKeys(data, ["COT_GOLD_NET", "CFTC_GOLD_NET"]);
  const groups = [
    { key: "etf", label: "ETF 持仓（各自原始单位）", rows: etfRows },
    { key: "cftc", label: "CFTC 净仓（各自原始单位）", rows: cftcRows },
  ];
  const rows = groups.flatMap(group => group.rows);
  const changes = rows.filter(fact => !reviewOnly && fact.change !== null && Number.isFinite(fact.change));
  const copy = topicCopy(topics, reviewOnly);
  const officialHistory = holdingsPoints(history.data);
  const latestOfficialDelta = officialHistory.length >= 2
    ? officialHistory[officialHistory.length - 1].value - officialHistory[officialHistory.length - 2].value
    : null;
  const detail = <div className="workbench-analysis-detail__body"><p>ETF 与 CFTC 使用各自披露频率和原始单位，不把单次披露拼成历史趋势。</p><pre>{JSON.stringify({ factors: rows, spdr_history: officialHistory, history_source: history.data?.series_sources?.GLD_HOLDINGS }, null, 2)}</pre></div>;
  const factorState = officialHistory.length ? `${officialHistory.length} 个 SPDR 披露点` : !data
    ? workspaceError ? "工作台因子读取失败" : workspaceLoading ? "工作台因子读取中" : "工作台因子缺失"
    : rows.length ? (changes.length ? "有单次披露" : "变化待补齐")
      : workspaceError ? "因子刷新失败 · 无可用读数" : workspaceLoading ? "因子读取中 · 暂无读数" : "因子缺失 · 待核验";
  const factorTone: FAStatusTone = latestOfficialDelta !== null
    ? (latestOfficialDelta > 0 ? "up" : latestOfficialDelta < 0 ? "down" : "neutral")
    : changes.length || rows.length ? "info" : "warn";
  const emptyMessage = !data
    ? workspaceError ? "工作台因子读取失败，资金数据暂不可用。请使用顶部“重新读取工作台”重试。" : workspaceLoading ? "等待工作台因子返回；不补造 ETF 或 CFTC 数值。" : "工作台未返回资金因子；不补造 ETF 或 CFTC 数值。"
    : "尚无 ETF 或 CFTC 结构化持仓观测。";
  const deltaLabel = (fact: GoldFact): string => {
    if (fact.change === null || reviewOnly || !Number.isFinite(fact.change)) {
      return "持平";
    }
    const unit = fact.change_unit === "contracts" ? "手" : fact.change_unit === "tonnes" ? "吨" : fact.change_unit;
    if (fact.change > 0) return `增仓 +${goldNumber(fact.change)} ${unit}`;
    if (fact.change < 0) return `减仓 -${goldNumber(Math.abs(fact.change))} ${unit}`;
    return `持平 0.00 ${unit}`;
  };
  return <ChartFrame title="资金参与" subtitle="ETF / CFTC 持仓变化 · 各自原始单位与披露期" status={<FAStatusPill tone={factorTone} dot={false}>{factorState}</FAStatusPill>} summary={copy.summary} condition={copy.condition} source={sourceText([...(officialHistory.length ? ["SPDR Gold Shares", ...cftcRows.map(fact => fact.source)] : rows.map(fact => fact.source))])} timeContext={[
    { label: "持仓观测日", value: officialHistory[officialHistory.length - 1]?.date ?? rows[0]?.observed_at, kind: officialHistory.length ? "date" : "datetime" },
    { label: "研究截止", value: copy.asOf, kind: "datetime" },
  ]} unit="ETF：吨；CFTC：手" comparisonWindow="各自披露期" detail={detail}>
    {officialHistory.length > 0 ? (
      <div className="workbench-segmented" role="tablist" aria-label="资金分类切换">
        {(["overview", "spdr", "cftc"] as const).map(value => (
          <button
            type="button"
            role="tab"
            aria-selected={tab === value}
            className={tab === value ? "is-active" : ""}
            onClick={() => setTab(value)}
            key={value}
          >
            {value === "overview" ? "总览" : value === "spdr" ? "SPDR 官方持金" : "CFTC 净仓"}
          </button>
        ))}
      </div>
    ) : null}

    {tab === "overview" && officialHistory.length > 0 ? (
      <div className="workbench-flow-overview">
        <div className="workbench-flow-overview-item" onClick={() => setTab("spdr")} role="button" tabIndex={0} title="点击切换至 SPDR 官方持金历史详情">
          <div className="workbench-flow-overview-header">
            <strong>SPDR 黄金 ETF（GLD）</strong>
            <span className="workbench-flow-tag">官方持金 · {officialHistory[officialHistory.length - 1]?.date}</span>
          </div>
          <div className="workbench-flow-overview-metric">
            <span className="workbench-flow-overview-val">
              {officialHistory[officialHistory.length - 1]?.value.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} <small>吨</small>
            </span>
            {latestOfficialDelta !== null ? (
              <FAStatusPill tone={latestOfficialDelta > 0 ? "up" : latestOfficialDelta < 0 ? "down" : "neutral"} dot={false}>
                {latestOfficialDelta > 0 ? `增仓 +${latestOfficialDelta.toFixed(2)} 吨` : latestOfficialDelta < 0 ? `减仓 -${Math.abs(latestOfficialDelta).toFixed(2)} 吨` : "持平 0.00 吨"}
              </FAStatusPill>
            ) : null}
          </div>
          <FlowSparkHistogram history={history} />
        </div>

        {cftcRows.length ? (
          <div className="workbench-flow-overview-item" onClick={() => setTab("cftc")} role="button" tabIndex={0} title="点击切换至 CFTC 净仓详情">
            {cftcRows.map(fact => {
              const hasChange = fact.change !== null && !reviewOnly && Number.isFinite(fact.change);
              const isIncrease = hasChange && (fact.change as number) > 0;
              const isDecrease = hasChange && (fact.change as number) < 0;
              const changeTone: FAStatusTone = !hasChange ? "dim" : isIncrease ? "up" : isDecrease ? "down" : "neutral";
              return (
                <div key={fact.key} className="workbench-flow-overview-cftc-block">
                  <div className="workbench-flow-overview-header">
                    <strong>{fact.label}</strong>
                    <span className="workbench-flow-tag">单次披露 · {dateText(fact.observed_at)}</span>
                  </div>
                  <div className="workbench-flow-overview-metric">
                    <span className="workbench-flow-overview-val">
                      {numberText(fact.value)} <small>{fact.unit === "contracts" ? "手" : fact.unit}</small>
                    </span>
                    {hasChange ? (
                      <FAStatusPill tone={changeTone} dot={false}>
                        {deltaLabel(fact)}
                      </FAStatusPill>
                    ) : null}
                  </div>
                  <div className="workbench-positioning-delta-line">
                    <span className={`workbench-positioning-delta-text ${isIncrease ? "is-positive" : isDecrease ? "is-negative" : ""}`}>
                      {fact.change === null || reviewOnly ? "暂无可比变化" : `${fact.change > 0 ? "增加" : fact.change < 0 ? "减少" : "持平"} · ${factChange(fact)}`}
                    </span>
                    <span className="workbench-option-comparison-meta">单次披露，暂无连续历史。</span>
                  </div>
                </div>
              );
            })}
          </div>
        ) : null}
      </div>
    ) : null}

    {tab === "spdr" && officialHistory.length > 0 ? (
      <GoldHoldingsHistory history={history} />
    ) : null}

    {tab === "cftc" && officialHistory.length > 0 ? (
      <div className="workbench-positioning-groups">
        <section className="workbench-positioning-group">
          <div className="workbench-chart-subheading workbench-positioning-subheading">
            <strong>CFTC 净仓（各自原始单位）</strong>
            <span>单次披露 · 方向与数值</span>
          </div>
          {cftcRows.length ? (
            <div className="workbench-positioning-rows">
              {cftcRows.map(fact => {
                const hasChange = fact.change !== null && !reviewOnly && Number.isFinite(fact.change);
                const isIncrease = hasChange && (fact.change as number) > 0;
                const isDecrease = hasChange && (fact.change as number) < 0;
                const changeTone: FAStatusTone = !hasChange ? "dim" : isIncrease ? "up" : isDecrease ? "down" : "neutral";
                return (
                  <div className="workbench-positioning-row" key={fact.key}>
                    <div className="workbench-positioning-row-main">
                      <div className="workbench-positioning-label-group">
                        <strong>{fact.label}</strong>
                        <span className="workbench-positioning-date">{dateText(fact.observed_at)}</span>
                      </div>
                      <div className="workbench-positioning-kpi">
                        <b>{numberText(fact.value)} {fact.unit}</b>
                        {hasChange ? (
                          <FAStatusPill tone={changeTone} dot={false}>
                            {deltaLabel(fact)}
                          </FAStatusPill>
                        ) : null}
                      </div>
                    </div>
                    <div className="workbench-positioning-delta-line">
                      <span className={`workbench-positioning-delta-text ${isIncrease ? "is-positive" : isDecrease ? "is-negative" : ""}`}>
                        {fact.change === null || reviewOnly ? "暂无可比变化" : `${fact.change > 0 ? "增加" : fact.change < 0 ? "减少" : "持平"} · ${factChange(fact)}`}
                      </span>
                      {hasChange ? <span className="workbench-option-comparison-meta">单次披露，暂无连续历史。</span> : null}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : <ChartEmpty message="尚无 CFTC 结构化观测。" />}
        </section>
      </div>
    ) : null}

    {officialHistory.length === 0 ? (
      rows.length ? <div className="workbench-positioning-groups">{groups.map(group => (
        <section className="workbench-positioning-group" key={group.key}>
          <div className="workbench-chart-subheading workbench-positioning-subheading"><strong>{group.label}</strong><span>单次披露 · 方向与数值</span></div>
          {group.rows.length ? <div className="workbench-positioning-rows">{group.rows.map(fact => {
            const hasChange = fact.change !== null && !reviewOnly && Number.isFinite(fact.change);
            const isIncrease = hasChange && (fact.change as number) > 0;
            const isDecrease = hasChange && (fact.change as number) < 0;
            const changeTone: FAStatusTone = !hasChange ? "dim" : isIncrease ? "up" : isDecrease ? "down" : "neutral";
            return (
              <div className="workbench-positioning-row" key={fact.key}>
                <div className="workbench-positioning-row-main">
                  <div className="workbench-positioning-label-group">
                    <strong>{fact.label}</strong>
                    <span className="workbench-positioning-date">{dateText(fact.observed_at)}</span>
                  </div>
                  <div className="workbench-positioning-kpi">
                    <b>{numberText(fact.value)} {fact.unit}</b>
                    {hasChange ? (
                      <FAStatusPill tone={changeTone} dot={false}>
                        {deltaLabel(fact)}
                      </FAStatusPill>
                    ) : null}
                  </div>
                </div>
                <div className="workbench-positioning-delta-line">
                  <span className={`workbench-positioning-delta-text ${isIncrease ? "is-positive" : isDecrease ? "is-negative" : ""}`}>
                    {fact.change === null || reviewOnly ? "暂无可比变化" : `${fact.change > 0 ? "增加" : fact.change < 0 ? "减少" : "持平"} · ${factChange(fact)}`}
                  </span>
                  {hasChange ? <span className="workbench-option-comparison-meta">单次披露，暂无连续历史。</span> : null}
                </div>
              </div>
            );
          })}</div> : <ChartEmpty message={`尚无${group.label}结构化观测。`} />}
        </section>
      ))}</div> : data ? <ChartEmpty message={emptyMessage} /> : <div className="workbench-analysis-loading" role="status"><strong>{factorState}</strong><span>{emptyMessage}</span></div>
    ) : null}
  </ChartFrame>;
}

type ImpactRow = { label: string; keys: string[]; topicKeys: string[] };
const IMPACT_ROWS: ImpactRow[] = [
  { label: "实际利率", keys: ["REAL10Y", "REAL_10Y"], topicKeys: ["real_rates"] },
  { label: "美元", keys: ["DXY"], topicKeys: ["dollar"] },
  { label: "通胀预期", keys: ["T10YIE"], topicKeys: ["growth_inflation"] },
  { label: "能源", keys: ["WTI_SPOT", "BRENT_SPOT"], topicKeys: ["oil"] },
  { label: "信用", keys: ["HY_OAS"], topicKeys: ["credit"] },
  { label: "资金", keys: ["GLD_HOLDINGS", "COT_GOLD_NET", "SOFR", "TGA", "RESERVES"], topicKeys: ["flows", "liquidity"] },
];

function impactCell(value: GoldImpact | null, reviewOnly: boolean, status?: GoldFact["status"]) {
  return legacyGoldImpact(value, reviewOnly, status);
}

function MacroImpactMatrix({ data, reviewOnly, topics, workspaceLoading, workspaceError }: { data: GoldWorkspace | null; reviewOnly: boolean; topics: GoldResearchTopic[]; workspaceLoading: boolean; workspaceError: Error | null }) {
  const copy = topicCopy(topics, reviewOnly);
  const rows = IMPACT_ROWS.map(row => {
    const fact = row.keys.map(key => data?.factors.find(item => item.key === key)).find((item): item is GoldFact => Boolean(item));
    const topic = topics.find(item => row.topicKeys.includes(item.key));
    return { ...row, fact, topic };
  });
  const hasStructuredEvidence = rows.some(row => row.fact);
  const detail = <div className="workbench-analysis-detail__body"><p>短期和宏观影响按已保存的方向显示。缺了的因子标成未知，不凭涨跌猜测。</p></div>;
  const factorState = hasStructuredEvidence ? "方向分类" : !data
    ? workspaceError ? "工作台因子读取失败" : workspaceLoading ? "工作台因子读取中" : "工作台因子缺失"
    : workspaceError ? "因子刷新失败 · 无可用读数" : workspaceLoading ? "因子读取中 · 暂无读数" : "因子缺失 · 待核验";
  return <ChartFrame title="能源与风险" subtitle="宏观与短期影响矩阵 · 方向分类不是贡献率或评分" status={<FAStatusPill tone={hasStructuredEvidence ? "info" : "warn"} dot={false}>{factorState}</FAStatusPill>} summary={copy.summary} condition={copy.condition} source={sourceText(rows.map(row => row.fact?.source).concat(topics.length ? ["研究主题"] : []))} timeContext={[
    { label: "研究截止", value: copy.asOf, kind: "datetime" },
  ]} unit="方向分类（无数值单位）" comparisonWindow="短期 / 宏观" detail={detail}>
    <div className="workbench-impact-matrix" role="table" aria-label="宏观因子短期与宏观影响矩阵"><div className="workbench-impact-matrix__row workbench-impact-matrix__head" role="row"><span role="columnheader">因子</span><span role="columnheader">短期</span><span role="columnheader">宏观</span></div>{rows.map(row => { const short = impactCell(row.fact?.impact ?? null, reviewOnly, row.fact?.status); const macro = impactCell(row.fact?.macro_effect.impact ?? null, reviewOnly, row.fact?.status); return <details className="workbench-impact-matrix__row" key={row.label}><summary role="row"><span>{row.label}</span><span className={`workbench-impact-cell workbench-impact-cell--${short.tone}`} role="cell"><GoldImpactBadge presentation={short} /></span><span className={`workbench-impact-cell workbench-impact-cell--${macro.tone}`} role="cell"><GoldImpactBadge presentation={macro} /></span></summary><div className="workbench-impact-detail">{row.fact ? <><p>{row.fact.interpretation || row.fact.short_term_summary || "未提供说明。"}</p><p>观测：{dateText(row.fact.observed_at)} · 来源：{goldSourceLabel(row.fact.source)}</p></> : <p>该因素尚无可核验结构化观测。</p>}{row.topic?.falsification ? <p>改判条件：{firstParagraph(row.topic.falsification)}</p> : null}</div></details>; })}</div>
  </ChartFrame>;
}

function calendarStateLabel(value: WorkbenchCalendarData): string {
  if (value.status === "error") return "读取失败";
  if (value.freshness?.is_stale) return "日历已陈旧";
  return value.events.length ? "原始日历" : "暂无事件";
}

function eventDate(event: WorkbenchCalendarData["events"][number]): string | null {
  const value = event.pub_time ?? event.event_date;
  return validResearchTimestamp(value) || researchDate(value) ? value : null;
}

function timelineEvents(data: WorkbenchCalendarData | null): WorkbenchCalendarData["events"] {
  const reference = validResearchTimestamp(data?.generated_at) ? Date.parse(data.generated_at) : NaN;
  const referenceTime = Number.isFinite(reference) ? reference : Date.now();
  const dated = (data?.events ?? []).map((event, index) => ({
    event,
    index,
    time: Date.parse(eventDate(event) ?? ""),
  })).filter(item => Number.isFinite(item.time));
  const upcoming = dated
    .filter(item => item.event.release_state === "upcoming" || item.event.release_state === "pending" || item.time >= referenceTime)
    .sort((a, b) => a.time - b.time || a.index - b.index);
  const released = dated
    .filter(item => !upcoming.includes(item))
    .sort((a, b) => b.time - a.time || a.index - b.index);
  return [...upcoming, ...released].slice(0, 8).sort((a, b) => a.time - b.time || a.index - b.index).map(item => item.event);
}

function EventTimelineChart({ data, loading, error, reviewOnly, topics }: { data: WorkbenchCalendarData | null; loading: boolean; error: Error | null; reviewOnly: boolean; topics: GoldResearchTopic[] }) {
  const copy = topicCopy(topics, reviewOnly);
  const events = useMemo(() => timelineEvents(data), [data]);
  const detail = <div className="workbench-analysis-detail__body"><p>这里只看经济数据的发布时间、预期、实际和前值，不把普通新闻时间当成数据发布时间。</p></div>;
  const calendarStatus = error && data
    ? "刷新失败 · 使用上次日历"
    : loading && data
      ? "正在刷新 · 上次日历"
      : data ? calendarStateLabel(data) : "待核验";
  return <ChartFrame title="事件与预期差" subtitle="事件时间轴与实际/预期 · 原始发布时间与预期/实际配对" status={<FAStatusPill tone={error || data?.freshness?.is_stale || !data?.events.length ? "warn" : "info"} dot={false}>{calendarStatus}</FAStatusPill>} summary={copy.summary} condition={copy.condition} source="金十经济事件日历" timeContext={[
    { label: "日历结果生成时点", value: data?.generated_at, kind: "datetime" },
    { label: "研究截止", value: copy.asOf, kind: "datetime" },
  ]} unit="事件原始字段" comparisonWindow="事件发布时间序列" detail={detail}>
    {loading && !data ? <LoadingOrError loading={loading} error={error} label="经济事件日历" /> : null}
    {error && !data ? <LoadingOrError loading={loading} error={error} label="经济事件日历" /> : null}
    {loading && data ? <p className="workbench-analysis-inline-warning">正在刷新经济事件日历；当前图表保留上次读数。</p> : null}
    {error && data ? <p className="workbench-analysis-inline-warning">经济事件日历刷新失败；当前图表保留上次读数。</p> : null}
    {events.length ? <ol className="workbench-event-timeline">{events.map((event, index) => <li key={`${event.title}-${eventDate(event) ?? index}`}><span className="workbench-event-timeline__axis">{dateText(eventDate(event))}</span><span className="workbench-event-timeline__dot" /><div className="workbench-event-timeline__body"><div><strong>{event.title}</strong><FAStatusPill tone={event.release_state === "released" ? "neutral" : event.release_state === "upcoming" ? "warn" : "info"} dot={false}>{event.release_state === "released" ? "已公布" : event.release_state === "upcoming" ? "即将公布" : event.release_state === "pending" ? "待核验" : "状态未提供"}</FAStatusPill></div><p>{event.affect_txt || "未提供事件影响摘要。"}</p><div className="workbench-event-values"><span>实际：{event.actual ?? "—"}</span><span>预期：{event.consensus ?? "—"}</span><span>前值：{event.previous ?? "—"}</span></div></div></li>)}</ol> : <ChartEmpty message="暂无结构化事件时间轴。" detail="需要经济事件的发布时间、预期和实际字段；不以状态列表代替时间轴。" />}
  </ChartFrame>;
}

export function WorkbenchEvidenceCharts({ topicKey, data, reviewOnly, evidence, workspaceLoading = false, workspaceError = null }: { topicKey: string; data: GoldWorkspace | null; reviewOnly: boolean; evidence: WorkbenchEvidenceState; workspaceLoading?: boolean; workspaceError?: Error | null }) {
  const topicKeys = TOPIC_COPY_KEYS[topicKey] ?? [];
  const topics = data?.research.topics.filter(topic => topicKeys.includes(topic.key)) ?? [];
  const content = topicKey === "rates-dollar"
      ? <RatesAndMacroChart data={data} history={evidence.history.data} historyLoading={evidence.history.isLoading} historyError={evidence.history.error} reviewOnly={reviewOnly} topics={topics} workspaceLoading={workspaceLoading} workspaceError={workspaceError} />
    : topicKey === "policy-inflation"
      ? <PolicyProbabilityChart latest={evidence.fedwatch.data} history={evidence.fedwatch.history.data} loading={evidence.fedwatch.isLoading} historyLoading={evidence.fedwatch.history.isLoading} error={evidence.fedwatch.error} historyError={evidence.fedwatch.history.error} reviewOnly={reviewOnly} topics={topics} />
      : topicKey === "cme"
        ? <OptionsChart data={evidence.cme.data} loading={evidence.cme.isLoading} error={evidence.cme.error} reviewOnly={reviewOnly} topics={topics} />
        : topicKey === "flows"
          ? <PositioningChangeChart data={data} reviewOnly={reviewOnly} topics={topics} workspaceLoading={workspaceLoading} workspaceError={workspaceError} history={evidence.history} />
          : topicKey === "energy-risk"
            ? <MacroImpactMatrix data={data} reviewOnly={reviewOnly} topics={topics} workspaceLoading={workspaceLoading} workspaceError={workspaceError} />
            : <EventTimelineChart data={evidence.calendar.data} loading={evidence.calendar.isLoading} error={evidence.calendar.error} reviewOnly={reviewOnly} topics={topics} />;
  return <EvidenceRetryContext.Provider value={evidence.refetch}>{content}</EvidenceRetryContext.Provider>;
}
