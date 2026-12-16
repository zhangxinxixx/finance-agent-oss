import { useState, type Ref } from "react";
import { Link } from "react-router-dom";
import type { FedWatchMeeting, FedWatchOfficialPolicy } from "@/hooks/useFedWatch";
import type { FedWatchHistoryItem } from "@/hooks/useFedWatchHistory";
import {
  type BinPosition, classifyTargetBin, formatBin, formatPp, formatProbability,
  formatFedWatchBjt,
  formatOfficialPolicyRange,
  formatSignedBp,
  meetingProbabilities,
} from "./fedwatchFormat";

export function FedWatchRatePathChart({
  meetings,
  officialPolicy,
  selectedMeetingDate,
  onSelectMeeting,
}: {
  meetings: FedWatchMeeting[];
  officialPolicy?: FedWatchOfficialPolicy | null;
  selectedMeetingDate: string | null;
  onSelectMeeting: (meetingDate: string) => void;
}) {
  const validMeetings = meetings.filter(
    (m) => typeof m.expected_rate_pct === "number" && Number.isFinite(m.expected_rate_pct),
  );
  if (validMeetings.length === 0) {
    return (
      <div className="fedwatch-viz-card">
        <div className="fedwatch-viz-head">
          <h3>隐含政策利率路径</h3>
          <span>暂无连续会议利率样本</span>
        </div>
      </div>
    );
  }

  const width = 560;
  const height = 242;
  const padLeft = 48;
  const padRight = 24;
  const padTop = 26;
  const padBottom = 44;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const rates = validMeetings.map((m) => m.expected_rate_pct as number);
  if (typeof officialPolicy?.lower === "number") rates.push(officialPolicy.lower);
  if (typeof officialPolicy?.upper === "number") rates.push(officialPolicy.upper);
  const rawMin = Math.min(...rates);
  const rawMax = Math.max(...rates);
  const span = Math.max(rawMax - rawMin, 0.25);
  const yMin = Math.floor((rawMin - span * 0.2) * 8) / 8;
  const yMax = Math.ceil((rawMax + span * 0.2) * 8) / 8;
  const yRange = Math.max(yMax - yMin, 0.25);

  const xFor = (idx: number) =>
    validMeetings.length === 1 ? padLeft + plotW / 2 : padLeft + (idx / (validMeetings.length - 1)) * plotW;
  const yFor = (rate: number) => padTop + ((yMax - rate) / yRange) * plotH;

  const points = validMeetings.map((m, idx) => ({
    meeting: m,
    x: xFor(idx),
    y: yFor(m.expected_rate_pct as number),
  }));
  const pathD = points
    .map((pt, idx) => `${idx === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`)
    .join(" ");
  const areaD = `${pathD} L${points[points.length - 1].x.toFixed(1)},${(padTop + plotH).toFixed(1)} L${points[0].x.toFixed(1)},${(padTop + plotH).toFixed(1)} Z`;

  const ticks = 4;
  const yTicks = Array.from({ length: ticks + 1 }, (_, i) => yMin + (i / ticks) * yRange);
  const hasPolicyBand = typeof officialPolicy?.lower === "number" && typeof officialPolicy?.upper === "number";
  const bandTop = hasPolicyBand ? yFor(officialPolicy!.upper!) : 0;
  const bandBottom = hasPolicyBand ? yFor(officialPolicy!.lower!) : 0;
  const midpointY = typeof officialPolicy?.midpoint === "number" ? yFor(officialPolicy.midpoint) : null;

  return (
    <div className="fedwatch-viz-card">
      <div className="fedwatch-viz-head">
        <div>
          <h3>隐含政策利率路径</h3>
          <p>选择会议即可同步查看对应的区间概率。</p>
        </div>
        {hasPolicyBand ? (
          <span className="fedwatch-viz-badge">
            当前区间 {formatOfficialPolicyRange(officialPolicy)}
          </span>
        ) : null}
      </div>
      <div className="fedwatch-chart-wrap">
        <svg viewBox={`0 0 ${width} ${height}`} className="fedwatch-chart-svg" role="group" aria-label="FedWatch 隐含政策利率路径折线图">
          <defs>
            <linearGradient id="fedwatchPathFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--chart-blue)" stopOpacity="0.18" />
              <stop offset="100%" stopColor="var(--chart-blue)" stopOpacity="0.01" />
            </linearGradient>
          </defs>
          {yTicks.map((tick) => {
            const y = yFor(tick);
            return (
              <g key={tick.toFixed(4)}>
                <line x1={padLeft} y1={y} x2={width - padRight} y2={y} stroke="var(--chart-grid)" strokeDasharray="3 3" />
                <text x={padLeft - 8} y={y + 4} textAnchor="end" className="fedwatch-axis-text">
                  {tick.toFixed(2)}%
                </text>
              </g>
            );
          })}
          {hasPolicyBand ? (
            <rect
              x={padLeft}
              y={Math.min(bandTop, bandBottom)}
              width={plotW}
              height={Math.max(Math.abs(bandBottom - bandTop), 2)}
              fill="var(--gold-soft)"
            />
          ) : null}
          {midpointY !== null ? (
            <g>
              <line
                x1={padLeft}
                y1={midpointY}
                x2={width - padRight}
                y2={midpointY}
                stroke="var(--gold-accent)"
                strokeDasharray="4 4"
                strokeWidth="1.2"
              />
              <text x={width - padRight} y={midpointY - 5} textAnchor="end" className="fedwatch-policy-label">
                当前中点 {officialPolicy!.midpoint!.toFixed(3)}%
              </text>
            </g>
          ) : null}
          {points.length > 1 ? <path d={areaD} fill="url(#fedwatchPathFill)" /> : null}
          {points.length > 1 ? (
            <path d={pathD} fill="none" stroke="var(--chart-blue)" strokeWidth="2.2" strokeLinejoin="round" />
          ) : null}
          {points.map(({ meeting, x, y }, index) => {
            const selected = meeting.meeting_date === selectedMeetingDate;
            const labelY = index % 2 === 0 ? y - 10 : y + 17;
            return (
              <g
                key={meeting.meeting_date}
                className="fedwatch-node"
                onClick={() => onSelectMeeting(meeting.meeting_date)}
                role="button"
                tabIndex={0}
                aria-label={`选择 ${meeting.meeting_date} 会议`}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    onSelectMeeting(meeting.meeting_date);
                  }
                }}
              >
                <rect x={x - 17} y={Math.min(y - 20, height - 26)} width={34} height={Math.max(36, height - y + 18)} fill="transparent" />
                {selected ? <circle cx={x} cy={y} r={9} fill="var(--link-soft)" /> : null}
                <circle
                  cx={x}
                  cy={y}
                  r={selected ? 5 : 3.8}
                  fill={selected ? "var(--gold-accent)" : "var(--chart-marker-surface)"}
                  stroke={selected ? "var(--gold-accent)" : "var(--chart-blue)"}
                  strokeWidth="2.2"
                />
                <text x={x} y={Math.max(14, Math.min(height - padBottom - 4, labelY))} textAnchor="middle" className={`fedwatch-point-label${selected ? " is-selected" : ""}`}>
                  {(meeting.expected_rate_pct as number).toFixed(2)}%
                </text>
                <text x={x} y={height - 16} textAnchor="middle" className={`fedwatch-axis-text${selected ? " is-selected" : ""}`}>
                  {meeting.meeting_date.slice(2, 7)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

export function ProbabilityBar({ value, band }: { value: number; band?: BinPosition }) {
  return <span className="policy-bin-value" data-policy-band={band}>
    <span className="fedwatch-bin-track" aria-hidden="true">
      <span className="fedwatch-bin-fill" style={{ width: (value * 100) + "%" }} />
    </span>
    {formatProbability(value)}
  </span>;
}

export function FedWatchDistributionPanel({
  meetings, selectedMeetingDate, onSelectMeeting, officialPolicy, tableControls = false,
}: {
  meetings: FedWatchMeeting[];
  selectedMeetingDate: string | null;
  onSelectMeeting: (meetingDate: string) => void;
  officialPolicy?: FedWatchOfficialPolicy | null;
  tableControls?: boolean;
}) {
  const [showZeroBins, setShowZeroBins] = useState(false);
  const selected = meetings.find(m => m.meeting_date === selectedMeetingDate) ?? meetings[0];
  if (!selected) return null;
  const allBins = selected.bins ?? [];
  const activeBins = allBins.filter(bin => bin.probability > 0);
  const visible = showZeroBins || !activeBins.length ? allBins : activeBins;
  const probs = meetingProbabilities(selected);
  return <section className="policy-distribution">
    <div className="policy-bin-head">
      <h3 aria-live="polite">{selected.meeting_date} · 会后区间概率</h3>
      {activeBins.length > 0 && activeBins.length < allBins.length && <button type="button"
        className="fedwatch-toggle-btn" aria-pressed={showZeroBins} onClick={() => setShowZeroBins(prev => !prev)}>
        {showZeroBins ? "仅看非零区间" : "显示全部 " + allBins.length + " 档"}
      </button>}
    </div>
    {!tableControls && <div className="fedwatch-meeting-pills" role="group" aria-label="选择 FOMC 会议">
      {meetings.map(m => <button type="button" key={m.meeting_date} aria-pressed={selected === m}
        className={"fedwatch-meeting-pill" + (selected === m ? " is-active" : "")}
        onClick={() => onSelectMeeting(m.meeting_date)}>{m.meeting_date}</button>)}
    </div>}
    {visible.length ? <div className="policy-table-scroll">
      <table aria-label="各目标区间概率及百分点变化">
        <thead><tr><th>利率区间</th><th>概率</th>{tableControls && <><th>日变动</th><th>周变动</th><th>月变动</th></>}</tr></thead>
        <tbody>{visible.map(bin => {
          const pos = classifyTargetBin(bin, officialPolicy);
          return <tr key={bin.target_low + "/" + bin.target_high}>
            <td>{formatBin(bin)}</td>
            <td><ProbabilityBar value={bin.probability} band={pos} /></td>
            {tableControls && ["1d", "1w", "1m"].map(key => {
              const comparison = selected.comparisons?.[key];
              const delta = comparison?.bin_probability_deltas_pp?.find(row =>
                row.target_low === bin.target_low && row.target_high === bin.target_high);
              return <td key={key} title={comparison?.comparison_source_as_of
                ? "对比 " + formatFedWatchBjt(comparison.comparison_source_as_of) : undefined}>{formatPp(delta?.delta_pp)}</td>;
            })}
          </tr>;
        })}</tbody>
      </table>
    </div> : <p className="policy-hint">该会议暂未提供目标区间概率明细。</p>}
    {tableControls && <p className="policy-hint">变动单位为百分点，按相同利率区间对比。</p>}
    <div className="fedwatch-selected-meta">
      {!tableControls && <span>隐含利率 <strong>{selected.expected_rate_pct == null ? "—" : selected.expected_rate_pct.toFixed(3) + "%"}</strong></span>}
      {(!tableControls || selected !== meetings[0]) && selected.expected_change_bp != null && <span>相对基准 <strong>{formatSignedBp(selected.expected_change_bp, 1)}</strong></span>}
      {probs.below != null || probs.at != null || probs.above != null
        ? <span>低于 / 等于 / 高于基准 <strong>{[probs.below, probs.at, probs.above].map(formatProbability).join(" / ")}</strong></span>
        : <span>{officialPolicy?.lower == null || officialPolicy.upper == null ? "缺少官方基准，仅展示区间分布" : "方向概率未提供"}</span>}
    </div>
    {!tableControls && <p className="policy-hint">各场均与该快照的官方区间比较。“高于”指会后利率高于当时基准，无法单独说明这次会议是否加息。</p>}
  </section>;
}

export function FedWatchHistoryStrip({ items, loading, error, historyRef }: {
  historyRef: Ref<HTMLDetailsElement>;
  items: FedWatchHistoryItem[]; loading: boolean; error: boolean;
}) {
  if (!loading && !error && !items.length) return null;
  return <details className="policy-archive" ref={historyRef}>
    <summary>历史定价与年末概率（{items.length} 期，按来源时间）{loading ? " · 读取中" : error ? " · 历史读取失败" : ""}</summary>
    <p className="policy-hint">均为北京时间。方向概率缺失时，仍可打开“分布”查看各利率区间。同一场会议同时是下一次和年末会议时，两列对应同一结果。</p>
    <div className="policy-table-scroll"><table aria-label="历次快照中的会议概率">
      <thead><tr><th>来源时点</th><th>结果归档</th><th>当时官方区间</th><th>下次会议</th><th>降息 / 维持 / 加息</th>
        <th>年末会议</th><th>年末高于基准</th><th>查看</th></tr></thead>
      <tbody>{items.map(item => {
        const next = item.next_meeting;
        const year = item.source_as_of?.slice(0, 4);
        const end = year && item.year_end?.meeting_date.startsWith(year + "-12-") ? item.year_end : null;
        const params = item.snapshot_id && item.as_of && next ? new URLSearchParams({
          tab: "policy", policy_at: item.snapshot_id, policy_result_at: item.as_of, meeting: next.meeting_date,
        }) : null;
        return <tr key={item.snapshot_id + "/" + item.as_of}>
          <td>{formatFedWatchBjt(item.source_as_of).replace(" BJT", "")}</td>
          <td>{formatFedWatchBjt(item.as_of).replace(" BJT", "")}</td>
          <td>{formatOfficialPolicyRange(item.official_policy)}</td>
          <td>{next?.meeting_date ?? "—"}</td>
          <td>{next && [next.prob_below_current_target, next.prob_at_current_target, next.prob_above_current_target].some(p => p != null)
            ? [next.prob_below_current_target, next.prob_at_current_target, next.prob_above_current_target].map(formatProbability).join(" / ")
            : item.official_policy?.lower == null ? "缺少基准" : "方向未提供"}</td>
          <td>{end?.meeting_date ?? "—"}</td>
          <td>{formatProbability(end?.prob_above_current_target)}</td>
          <td>{params && <Link className="v338-text-link" to={"/market-monitor?" + params}>分布</Link>}</td>
        </tr>;
      })}</tbody>
    </table></div>
  </details>;
}
