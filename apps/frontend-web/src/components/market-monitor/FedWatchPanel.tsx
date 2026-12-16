import { useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, RefreshCw } from "lucide-react";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { FACard } from "@/components/shared/FACard";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { useMarketMonitor } from "@/hooks/useMarketMonitor";
import { formatMetricValue, marketMonitorStatusLabel } from "./format";
import { isDisplayable, shortDate } from "./marketMonitorQuality";
import { useFedWatch, type FedWatchMeeting, type FedWatchView } from "@/hooks/useFedWatch";
import type { FedWatchHistoryState } from "@/hooks/useFedWatchHistory";
import {
  classifyTargetBin, fedwatchPathPatternLabel, fedwatchReasonLabel, formatBin, formatFedWatchAge, formatFedWatchBjt,
  formatOfficialPolicyRange, formatProbability, formatSignedBp, leadingBins, meetingProbabilities,
} from "./fedwatchFormat";
import { FedWatchDistributionPanel, FedWatchHistoryStrip, FedWatchRatePathChart, ProbabilityBar } from "./FedWatchVisuals";

type Read = ReturnType<typeof useFedWatch>;

function number(value: number | null | undefined, digits = 2) {
  return typeof value !== "number" || !Number.isFinite(value) ? "—" : value.toFixed(digits);
}

function snapshotLabel({ data, loading, error }: Read) {
  if (loading) return data ? "正在刷新 · 沿用上次快照" : "正在读取";
  if (error) return data ? "FedWatch 刷新失败 · 沿用上次快照" : "FedWatch 读取失败";
  const health = data?.source_health;
  if (health?.status === "fresh" && health.actionable !== false) return "有效";
  if (health?.status === "stale") return "过期 · 仅供历史参考";
  if (health?.status === "parse_failed") return "数据解析失败";
  return data?.next_meeting ? "仅供参考" : "暂无概率快照";
}

function yearEnd(data: FedWatchView | null) {
  const year = data?.as_of?.slice(0, 4);
  const end = data?.year_end;
  return end && year && end.meeting_date.startsWith(year + "-12-") ? end : null;
}

function distribution(meeting: FedWatchMeeting) {
  const { below, at, above } = meetingProbabilities(meeting);
  return [below, at, above].map(formatProbability).join(" / ");
}

export function FedWatchBrief({ reloadToken }: { reloadToken: number }) {
  const state = useFedWatch(reloadToken);
  const { data } = state;
  const next = data?.next_meeting ?? data?.factor?.market_implied_path?.meetings?.[0];
  const leaders = leadingBins(next);
  const end = yearEnd(data);
  const label = snapshotLabel(state);
  return <Link className="policy-brief" to="/market-monitor#market-policy">
    <span>美联储利率预期 · CME FedWatch <ArrowRight size={13} aria-hidden="true" /></span>
    {next && leaders.length > 0 && <b>{next.meeting_date} · {leaders.map(formatBin).join(" / ")}　{formatProbability(leaders[0].probability)}</b>}
    {end && <span>年末高于基准 {formatProbability(meetingProbabilities(end).above)}</span>}
    <small>{label} {data?.as_of && formatFedWatchBjt(data.as_of)}</small>
  </Link>;
}

function PolicySummary({ data, next, onHistory }: {
  data: FedWatchView; next: FedWatchMeeting; onHistory?: () => void;
}) {
  const leaders = leadingBins(next);
  const odds = meetingProbabilities(next);
  const end = yearEnd(data);
  const year = data.as_of?.slice(0, 4);
  const official = data.official_policy ?? data.factor?.official_policy;
  const baseline = formatOfficialPolicyRange(official);
  const band = leaders.length === 1 ? classifyTargetBin(leaders[0], official) : "unknown";
  const directions = [["below", "降息", odds.below], ["at", "维持", odds.at], ["above", "加息", odds.above]] as const;
  return <div className="policy-summary">
    <div>
      <h3>下次会议 · {next.meeting_date}</h3>
      {leaders.length ? <><strong data-policy-band={band}>{formatProbability(leaders[0].probability)}</strong>
        <span>{leaders.map(formatBin).join(" / ")}</span>
        <small>{leaders.length > 1 ? "以上区间并列最高，概率分别列示" : "概率最高的会后目标利率区间"}</small></>
        : <p>目标区间分布未提供</p>}
    </div>
    <div>
      <h3>下次会议的利率方向</h3>
      {odds.below != null || odds.at != null || odds.above != null
        ? <dl>{directions.map(([position, name, value]) =>
            <div key={position} data-policy-band={value == null ? "unknown" : position}>
              <dt>{name}</dt><dd>{formatProbability(value)}</dd>
            </div>)}</dl>
        : <p>{baseline === "—" ? "缺少当时的官方目标区间" : "该快照未提供方向概率"}</p>}
      <small>{baseline === "—" ? "缺少基准时只显示会后区间分布。" : "相对联邦基金目标区间 " + baseline}</small>
    </div>
    <div>
      <h3>{year} 年末净加息概率</h3>
      {end ? <><strong>{formatProbability(meetingProbabilities(end).above)}</strong>
        <span>{end.meeting_date}</span>
        <small>{meetingProbabilities(end).above == null ? "缺少相对官方目标区间的概率。" : "年末目标区间高于快照时的官方区间。"}</small></>
        : <><p>{year && next.meeting_date.slice(0, 4) > year ? "本年无后续会议报价" : "快照未覆盖当年 12 月会议"}</p>
          {onHistory ? <button type="button" className="v338-text-link" onClick={onHistory}>查看年末概率的历史记录</button>
            : <small>暂时无法比较年末与当时的目标区间。</small>}</>}
    </div>
  </div>;
}

function RateTransmission({ readings }: { readings: ReturnType<typeof useMarketMonitor> }) {
  function reading(key: string, label: string) {
    const metric = readings.data?.metrics?.find(m => m.key === key);
    if (!isDisplayable(metric) || metric.is_synthetic) return <span>{label} —</span>;
    const quality = metric.status === "ok" ? "" : " · " + marketMonitorStatusLabel(metric.status);
    return <span>{label} <b>{formatMetricValue(metric.latest_value, 3)}{metric.unit === "index" ? " 点" : metric.unit}</b>
      <small> {shortDate(metric.latest_date)}{quality}</small></span>;
  }
  return <section className="policy-transmission">
    <h3>加息后看什么 <small>独立观测 · 月-日</small></h3>
    {readings.isError && <p role="status">行情读取失败，保留独立的会议概率。</p>}
    <dl>
      <div><dt>隔夜利率</dt><dd>{reading("EFFR", "EFFR")}{reading("SOFR", "SOFR")}
        <p>目标区间引导隔夜拆借利率。担保融资还受抵押品供需影响。</p></dd></div>
      <div><dt>后续预期</dt><dd>{reading("US02Y", "2Y 美债")}{reading("US10Y", "10Y 美债")}
        <p>2 年期对政策预期更敏感。加息已被消化时，收益率也可能回落。</p></dd></div>
      <div><dt>黄金压力</dt><dd>{reading("REAL_10Y", "10Y 实际")}{reading("DXY", "美元指数")}
        <p>实际利率上升会提高持金成本。若美元同步走强，黄金通常更承压。</p></dd></div>
    </dl>
  </section>;
}

export function FedWatchContent({ state, compact = false, historyState, onRefresh, transmission }: {
  transmission?: ReactNode;
  state: Read; compact?: boolean; historyState?: FedWatchHistoryState; onRefresh?: () => void;
}) {
  const { data, loading, error } = state;
  const label = snapshotLabel(state);
  const fresh = !loading && !error && data?.source_health?.status === "fresh" && data.source_health.actionable !== false;
  const history = useRef<HTMLDetailsElement>(null);
  const sorted = [...(historyState?.items ?? [])].sort((a, b) =>
    (Date.parse(b.source_as_of ?? "") || 0) - (Date.parse(a.source_as_of ?? "") || 0));
  const later = sorted[0]?.source_as_of;
  function showHistory() {
    if (!history.current) return;
    history.current.open = true;
    history.current.querySelector("summary")?.focus();
    history.current.scrollIntoView({ block: "nearest" });
  }
  const meetings = data?.factor?.market_implied_path?.meetings ?? [];
  const next = data?.next_meeting ?? meetings[0];
  const official = data?.official_policy ?? data?.factor?.official_policy;
  const [selectedDate, select] = useState<string | null>(null);
  const active = meetings.find(row => row.meeting_date === selectedDate) ?? meetings[0];
  const repricing = data?.repricing;
  const directions: Record<string, string> = { hawkish: "偏鹰", dovish: "偏鸽", neutral: "中性" };
  const strengths: Record<string, string> = { weak: "弱", medium: "中", strong: "强" };
  const quality = data?.quality_summary as {
    available_tab_count?: number; captured_tab_count?: number; comparison_coverage?: Record<string, number>;
    missing?: Array<{ window?: string; meeting_date?: string; availability?: string }>;
  } | null;
  const table = <div className="policy-meetings">
    <h3>各次会议定价 <small>日、周、月变化为隐含利率变化（bp）</small></h3>
    <div className="policy-table-scroll"><table aria-label="各次会议的最高概率区间与隐含利率">
      <thead><tr><th>会议日期</th><th>最高概率区间</th><th>概率</th><th>隐含利率</th>
        <th>日变化</th><th>周变化</th><th>月变化</th></tr></thead>
      <tbody>{meetings.map(m => {
        const leading = leadingBins(m);
        const selected = active?.meeting_date === m.meeting_date;
        return <tr key={m.meeting_date} data-current={selected} onClick={() => select(m.meeting_date)}>
          <td><button type="button" aria-pressed={selected} onClick={event => {
            event.stopPropagation(); select(m.meeting_date);
          }}>{m.meeting_date}</button></td>
          <td>{leading.map(formatBin).join(" / ") || "—"}</td>
          <td>{leading.length ? <ProbabilityBar value={leading[0].probability} /> : "—"}</td>
          <td>{m.expected_rate_pct == null ? "—" : number(m.expected_rate_pct, 3) + "%"}</td>
          {["1d", "1w", "1m"].map(w => {
            const delta = m.comparisons?.[w]?.expected_rate_delta_bp;
            const change = number(delta);
            const displayed = Number(change);
            const direction = displayed > 0 ? "higher" : displayed < 0 ? "lower" : undefined;
            return <td key={w} data-rate-change={direction}>{displayed > 0 ? "+" : ""}{change}</td>;
          })}
        </tr>;
      })}</tbody>
    </table></div>
    <p className="policy-hint">选择会议查看所有利率区间。隐含利率为目标区间中点的概率加权值。</p>
  </div>;
  const status = <div className="policy-clock">
    <FAStatusPill tone={fresh ? "info" : "warn"}>{label}</FAStatusPill>
    {data?.as_of && <span>来源 <time dateTime={data.as_of}>{formatFedWatchBjt(data.as_of)}</time></span>}
    {data?.source_health?.collected_at && <span>入库 {formatFedWatchBjt(data.source_health.collected_at)}</span>}
    {official?.lower != null && official.upper != null && <span>{fresh ? "官方目标区间" : "当时官方区间"} <b>{formatOfficialPolicyRange(official)}</b></span>}
    {data?.coverage_status === "partial" && <span>部分期限缺失</span>}
    {typeof data?.source_health?.age_seconds === "number" && <span>时龄 {formatFedWatchAge(data.source_health.age_seconds)}</span>}
    {!compact && later && data?.as_of && Date.parse(later) > Date.parse(data.as_of) &&
      <button type="button" className="v338-text-link" onClick={showHistory}>另有更晚的来源观测 · {formatFedWatchBjt(later)}</button>}
  </div>;
  return <FACard title="美联储利率预期 · CME FedWatch" className="policy-outlook" action={<>
    {onRefresh && <button className="v338-btn v338-btn-sm" type="button" onClick={onRefresh} disabled={loading}>
      <RefreshCw size={13} aria-hidden="true" />刷新预期</button>}
    <a className="v338-text-link" href="https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"
      target="_blank" rel="noreferrer">CME 官方来源</a>
  </>}>
    <div data-testid="fedwatch-panel">
      {status}
      {data && !fresh && !loading && <p className="policy-warning">
        {error ? "刷新失败，以下沿用上次快照。" : data.source_health?.reason ? fedwatchReasonLabel(data.source_health.reason) + "。" : ""}
        以下为历史定价，不能作为当前加息或降息判断。
      </p>}
      {data && next && <PolicySummary data={data} next={next}
        onHistory={!compact && sorted.some(row => row.year_end?.prob_above_current_target != null) ? showHistory : undefined} />}
      {data && next && <div className="policy-definition">
        {official?.midpoint != null && next.expected_rate_pct != null &&
          <span>官方中点 <b>{number(official.midpoint, 3)}%</b>　下次会议隐含中点 <b>{number(next.expected_rate_pct, 3)}%</b>　相差 <b>{formatSignedBp(next.expected_change_bp, 1)}</b></span>}
        <span><b>年内至少一次加息</b>　缺少跨会议的联合概率。只看年末利率会漏掉先加息再降息的情况。</span>
      </div>}
      {meetings.length ? <>
        {compact ? <ResearchDetails label="查看完整会议概率表与区间分布">{table}</ResearchDetails> :
          <div className="policy-grid">{table}
            <div className="policy-detail">
              <FedWatchDistributionPanel meetings={meetings} selectedMeetingDate={active.meeting_date}
                officialPolicy={official} onSelectMeeting={select} tableControls />
              {transmission}
            </div>
          </div>}
        {fresh && repricing?.direction && <p className="policy-hint">政策路径重定价　{directions[repricing.direction] ?? "待核验"}
          {repricing.strength && " · " + (strengths[repricing.strength] ?? "强度待核验")}　日 {formatSignedBp(repricing.delta_1d_bp)}　周 {formatSignedBp(repricing.delta_1w_bp)}
          {repricing.path_pattern && " · " + fedwatchPathPatternLabel(repricing.path_pattern)}</p>}
        <ResearchDetails label="隐含利率路径与各会后方向概率">
          <div className="policy-grid">
            <FedWatchRatePathChart meetings={meetings} officialPolicy={official} selectedMeetingDate={active.meeting_date} onSelectMeeting={select} />
            <div className="policy-table-scroll"><table aria-label="会议后目标区间相对快照基准">
              <thead><tr><th>会议</th><th>低于 / 维持 / 高于基准</th><th>中点差</th></tr></thead>
              <tbody>{meetings.map(m => <tr key={m.meeting_date}><td>{m.meeting_date}</td><td>{distribution(m)}</td>
                <td>{formatSignedBp(m.expected_change_bp)}</td></tr>)}</tbody>
            </table></div>
          </div>
        </ResearchDetails>
      </> : !loading && !error && <p className="policy-hint">未提供完整会议路径。</p>}
      {!compact && historyState && <FedWatchHistoryStrip {...historyState} items={sorted} historyRef={history} />}
      <p className="policy-hint">历史比较未提供时显示 —（未知）。远期方向比较会后区间与快照基准，不能解读为该次会议的单独行动概率。</p>
      {data && <ResearchDetails label="查看快照来源与覆盖">
        <p>快照编号 {data.snapshot_id ?? "未提供"} · 来源 {formatFedWatchBjt(data.as_of)} · 时效阈值 {formatFedWatchAge(data.source_health?.allowed_staleness_seconds)}</p>
        <a href="https://www.federalreserve.gov/economy-at-a-glance-policy-rate.htm" className="v338-text-link" target="_blank" rel="noreferrer">核对美联储公布的目标区间</a>
        {quality && <p>会议覆盖 {quality.captured_tab_count ?? meetings.length} / {quality.available_tab_count ?? "—"} 场。
          比较覆盖 {["current", "1d", "1w", "1m"].map(k => k + " " + (quality.comparison_coverage?.[k] ?? "—")).join(" · ")}</p>}
        {!!quality?.missing?.length && <p>缺失历史窗 {quality.missing.map(m => [m.meeting_date, m.window, m.availability].join(" ")).join("、")}</p>}
      </ResearchDetails>}
    </div>
  </FACard>;
}

export function FedWatchPanel({
  compact = false,
  historyState,
  reloadToken: externalReloadToken,
  onRefresh,
}: {
  compact?: boolean;
  historyState?: FedWatchHistoryState;
  reloadToken?: number;
  onRefresh?: () => void;
} = {}) {
  const [internalReloadToken, setInternalReloadToken] = useState(0);
  const effectiveToken = externalReloadToken ?? internalReloadToken;
  const state = useFedWatch(effectiveToken);
  const readings = useMarketMonitor("1D", false);
  const handleRefresh = onRefresh ?? (() => setInternalReloadToken((value) => value + 1));
  return (
    <FedWatchContent
      state={state}
      compact={compact}
      historyState={!compact ? historyState : undefined}
      transmission={<RateTransmission readings={readings} />}
      onRefresh={() => { handleRefresh(); readings.refetch(); }}
    />
  );
}
