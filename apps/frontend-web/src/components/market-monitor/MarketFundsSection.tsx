import { useMemo, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ExternalLink, RefreshCw } from "lucide-react";
import type {
  MarketCotHistoryPoint,
  MarketCotReportSummary,
  MarketCotReportType,
  MarketEtfFundSummary,
  MarketEtfHistoryPoint,
  MarketFundsAvailability,
  MarketSourceRefItem,
} from "@/adapters/marketFunds";
import { safeExternalUrl } from "@/adapters/marketFunds";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import { useMarketFunds } from "@/hooks/useMarketFunds";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { readableWarning } from "@/lib/researchReading";
import type { MarketMonitorMetric, MarketMonitorSourceTraceItem } from "@/types/market-monitor";
import { findMetric } from "./format";
import { changeNumber, isDisplayable, metricChangeUnit } from "./marketMonitorQuality";
import { SourceTracePanel } from "./SourceTracePanel";

function overviewChange(metric: MarketMonitorMetric) {
  const change = changeNumber(metric.one_week_change);
  if (change === null) return "—";
  const unit = metricChangeUnit(metric);
  if (unit === "%") return `${change.toLocaleString("zh-CN", { signDisplay: "exceptZero" })}%`;
  return unit === "吨" ? formatSignedTonnes(change) : formatSignedContracts(change);
}

function availabilityTone(status: MarketFundsAvailability): FAStatusTone {
  if (status === "available") return "up";
  if (status === "partial") return "warn";
  return "dim";
}

function availabilityLabel(status: MarketFundsAvailability): string {
  if (status === "available") return "已接入";
  if (status === "partial") return "部分可用";
  return "暂不可用";
}

function formatTonnes(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${value.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} 吨`;
}

function formatSignedTonnes(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${value.toLocaleString("zh-CN", {
    signDisplay: "exceptZero",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} 吨`;
}

function formatContracts(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${Math.round(value).toLocaleString("zh-CN")} 张`;
}

function formatSignedContracts(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${Math.round(value).toLocaleString("zh-CN", { signDisplay: "exceptZero" })} 张`;
}

function formatShortDateLabel(value: string | null | undefined): string {
  if (!value) return "—";
  return value.length >= 10 ? value.slice(5, 10) : value;
}

function deltaColor(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value) || value === 0) return "var(--ink-3)";
  return value > 0 ? "var(--impact-support-ink)" : "var(--impact-pressure-ink)";
}

function verificationBadgeLabel(status: string | null | undefined, fallback: string): string {
  if (!status) return fallback;
  const normalized = status.toLowerCase();
  if (normalized === "verified" || normalized === "official" || normalized === "official_primary") return "官方主源已核验";
  if (normalized === "single_source") return "单一来源";
  if (normalized === "needs_review" || normalized === "pending") return "待复核";
  if (normalized === "unverified" || normalized === "unavailable") return "未接入 / 待核验";
  return status;
}

function freshnessLabel(status: string | null | undefined): string {
  if (!status || status === "unknown") return "披露时效待核验";
  const normalized = status.toLowerCase();
  if (normalized === "fresh" || normalized === "ok") return "按周披露 · 时效正常";
  if (normalized === "stale" || normalized === "lagging") return "披露已过期 · 仅供回看";
  if (normalized === "unavailable") return "时效不可用";
  return status;
}

function cotReading(report: MarketCotReportSummary, previous?: MarketCotHistoryPoint | null) {
  const { managed_money_net: net, managed_money_net_change: change } = report;
  if (net === null) return "净仓未提供，无法判断多空方向。";
  const side = net > 0 ? "净多" : net < 0 ? "净空" : "多空持平";
  const prior = previous?.managed_money_net;
  if (change === null) return `管理基金${side}，周变动未提供。`;
  if (change === 0) return `管理基金${side}，净仓与上周持平。`;
  const movement = change > 0 ? "增加" : "减少";
  let summary = `${side}，净仓较上周${movement}`;
  if (prior != null && net !== 0) {
    if (prior === 0) summary = `从多空持平转为${side}`;
    else if (prior > 0 && net < 0) summary = "由净多转为净空";
    else if (prior < 0 && net > 0) summary = "由净空转为净多";
    else summary = side + ((net > 0) === (change > 0) ? "扩大" : "收窄");
  }
  const leg = (name: string, value: number | null, before?: number | null) =>
    value == null || before == null ? null : name + (value > before ? "加仓" : value < before ? "减仓" : "持平");
  const longs = leg("多头", report.managed_money_long, previous?.managed_money_long);
  const shorts = leg("空头", report.managed_money_short, previous?.managed_money_short);
  return `管理基金${summary}${longs && shorts ? `，${longs}、${shorts}` : ""}。`;
}

function SourceRefLinks({
  refs,
  fallbackText,
}: {
  refs: MarketSourceRefItem[];
  fallbackText: string;
}) {
  const linkable = refs.filter((item) => item.url);
  if (linkable.length === 0) {
    const labels = refs.map((item) => item.label || item.source).filter(Boolean);
    return <span className="text-[12px] text-[var(--ink-3)]">{labels.length > 0 ? labels.join(" · ") : fallbackText}</span>;
  }
  return (
    <span className="flex flex-wrap items-center gap-2">
      {linkable.map((ref, idx) => (
        <a
          key={`${ref.url}-${idx}`}
          href={ref.url!}
          target="_blank"
          rel="noopener noreferrer"
          className="v338-text-link"
        >
          <span>{ref.label === "cftc" ? "CFTC 原表" : ref.label || ref.source || "原始来源"}</span>
          <ExternalLink size={12} aria-hidden="true" />
        </a>
      ))}
    </span>
  );
}

function GldHoldingsTrendChart({
  history,
  isLoading,
}: {
  history: MarketEtfHistoryPoint[];
  isLoading: boolean;
}) {
  const validPoints = useMemo(
    () =>
      history.filter(
        (point): point is MarketEtfHistoryPoint & { holdings_tonnes: number } =>
          typeof point.holdings_tonnes === "number" && Number.isFinite(point.holdings_tonnes),
      ),
    [history],
  );
  const [activeDate, setActiveDate] = useState<string | null>(null);
  const selected = validPoints.find(point => point.observation_date === activeDate) ?? validPoints[validPoints.length - 1];

  if (validPoints.length === 0) {
    return (
      <div className="market-funds-empty-chart" role="status">
        <p>{isLoading ? "正在读取 SPDR GLD 日频持仓序列…" : "暂无可绘制的 SPDR GLD 历史持仓序列；缺数不补零、不插值。"}</p>
      </div>
    );
  }

  const width = 560;
  const height = 220;
  const padLeft = 58;
  const padRight = 18;
  const padTop = 18;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const values = validPoints.map((p) => p.holdings_tonnes);
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const span = Math.max(maxVal - minVal, 2);
  const yMin = minVal - span * 0.14;
  const yMax = maxVal + span * 0.14;

  const days = validPoints.map(p => Date.parse(p.observation_date));
  const windowMs = days[days.length - 1] - days[0];
  const xAt = (idx: number) => !windowMs ? padLeft + plotW / 2 : padLeft + (days[idx] - days[0]) / windowMs * plotW;
  const yAt = (val: number) => padTop + ((yMax - val) / (yMax - yMin || 1)) * plotH;

  const polylinePoints = validPoints.map((p, idx) => `${xAt(idx).toFixed(1)},${yAt(p.holdings_tonnes).toFixed(1)}`).join(" ");
  const areaPath =
    validPoints.length >= 2
      ? `M ${xAt(0).toFixed(1)} ${(padTop + plotH).toFixed(1)} ${validPoints
          .map((p, idx) => `L ${xAt(idx).toFixed(1)} ${yAt(p.holdings_tonnes).toFixed(1)}`)
          .join(" ")} L ${xAt(validPoints.length - 1).toFixed(1)} ${(padTop + plotH).toFixed(1)} Z`
      : null;

  const tickValues = [yMax, (yMax + yMin) / 2, yMin];
  const xTickIndices =
    validPoints.length === 1
      ? [0]
      : validPoints.length === 2
        ? [0, 1]
        : [0, Math.floor((validPoints.length - 1) / 2), validPoints.length - 1];

  return (
    <div className="market-funds-chart-wrap">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="market-funds-svg"
        role="img"
        aria-label="SPDR GLD 黄金持仓历史趋势图（单位：吨）"
      >
        {tickValues.map((val, idx) => {
          const y = yAt(val);
          return (
            <g key={`y-grid-${idx}`}>
              <line x1={padLeft} x2={width - padRight} y1={y} y2={y} stroke="var(--chart-grid)" strokeDasharray="3 4" />
              <text x={padLeft - 8} y={y + 4} textAnchor="end" fill="var(--ink-3)" fontSize="13">
                {val.toFixed(1)}
              </text>
            </g>
          );
        })}

        {areaPath ? <path d={areaPath} fill="var(--gold-soft)" opacity="0.65" /> : null}
        {validPoints.length >= 2 ? (
          <polyline
            points={polylinePoints}
            fill="none"
            stroke="var(--chart-gold)"
            strokeWidth="2.2"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        ) : null}

        {validPoints.map((point, idx) => {
          const cx = xAt(idx);
          const cy = yAt(point.holdings_tonnes);
          const isSelected = selected?.observation_date === point.observation_date;
          return (
            <circle
              key={`${point.observation_date}-${idx}`}
              cx={cx}
              cy={cy}
              r={isSelected ? 5 : validPoints.length <= 20 ? 3.5 : 2.5}
              fill={isSelected ? "var(--chart-gold)" : "var(--chart-marker-surface)"}
              stroke="var(--chart-gold)"
              strokeWidth="2"
              tabIndex={0}
              onMouseEnter={() => setActiveDate(point.observation_date)}
              onFocus={() => setActiveDate(point.observation_date)}
              aria-label={`${point.observation_date} · ${formatTonnes(point.holdings_tonnes)}`}
            >
              <title>{`${point.observation_date}：${formatTonnes(point.holdings_tonnes)}（日变动 ${formatSignedTonnes(point.daily_change_tonnes)}）`}</title>
            </circle>
          );
        })}

        {xTickIndices.map((idx, pos) => (
          <text
            key={`x-tick-${idx}`}
            x={xAt(idx)}
            y={height - 10}
            textAnchor={pos === 0 ? "start" : pos === xTickIndices.length - 1 ? "end" : "middle"}
            fill="var(--ink-3)"
            fontSize="13"
          >
            {formatShortDateLabel(validPoints[idx].observation_date)}
          </text>
        ))}
      </svg>

      <div className="market-funds-chart-readout fa-num">
        {selected ? (
          <>
            <span>图中观测 {selected.observation_date}</span>
            <strong>{formatTonnes(selected.holdings_tonnes)}</strong>
            <span style={{ color: deltaColor(selected.daily_change_tonnes) }}>
              日变动 {formatSignedTonnes(selected.daily_change_tonnes)}
            </span>
            <span style={{ color: deltaColor(selected.weekly_change_tonnes) }}>
              周变动 {formatSignedTonnes(selected.weekly_change_tonnes)}
            </span>
          </>
        ) : null}
      </div>

    </div>
  );
}

function CftcNetPositionChart({
  report,
  isLoading,
}: {
  report: MarketCotReportSummary | null;
  isLoading: boolean;
}) {
  const validPoints = useMemo(
    () =>
      (report?.history ?? []).filter(
        (point): point is MarketCotHistoryPoint & { managed_money_net: number } =>
          typeof point.managed_money_net === "number" && Number.isFinite(point.managed_money_net),
      ),
    [report],
  );
  const [activeDate, setActiveDate] = useState<string | null>(null);
  const selected = validPoints.find(point => point.report_date === activeDate) ?? validPoints[validPoints.length - 1];

  if (validPoints.length === 0) {
    return (
      <div className="market-funds-empty-chart" role="status">
        <p>{isLoading ? "正在读取 CFTC 管理基金净仓周频序列…" : "暂无可绘制的 CFTC 管理基金净仓历史序列；缺数不补零。"}</p>
      </div>
    );
  }

  const width = 560;
  const height = 220;
  const padLeft = 58;
  const padRight = 18;
  const padTop = 18;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const kValues = validPoints.map((p) => p.managed_money_net / 1000);
  const rawMin = Math.min(0, ...kValues);
  const rawMax = Math.max(0, ...kValues);
  const span = Math.max(rawMax - rawMin, 10);
  const yMin = rawMin < 0 ? rawMin - span * 0.12 : 0;
  const yMax = rawMax + span * 0.14;

  const yAt = (val: number) => padTop + ((yMax - val) / (yMax - yMin || 1)) * plotH;
  const zeroY = yAt(0);
  const slotW = plotW / Math.max(validPoints.length, 1);
  const barW = Math.max(6, Math.min(28, slotW * 0.62));

  const tickValues = yMin < 0 ? [yMax, 0, yMin] : [yMax, yMax / 2, 0];
  const xTickIndices =
    validPoints.length === 1
      ? [0]
      : validPoints.length === 2
        ? [0, 1]
        : [0, Math.floor((validPoints.length - 1) / 2), validPoints.length - 1];

  return (
    <div className="market-funds-chart-wrap">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="market-funds-svg"
        role="img"
        aria-label="CFTC 管理基金净仓周频柱状图（单位：千张）"
      >
        {tickValues.map((val, idx) => {
          const y = yAt(val);
          return (
            <g key={`cot-y-${idx}`}>
              <line
                x1={padLeft}
                x2={width - padRight}
                y1={y}
                y2={y}
                stroke={val === 0 ? "var(--border-strong)" : "var(--chart-grid)"}
                strokeDasharray={val === 0 ? undefined : "3 4"}
              />
              <text x={padLeft - 8} y={y + 4} textAnchor="end" fill="var(--ink-3)" fontSize="13">
                {val.toFixed(0)}k
              </text>
            </g>
          );
        })}

        {validPoints.map((point, idx) => {
          const kVal = point.managed_money_net / 1000;
          const x = padLeft + idx * slotW + (slotW - barW) / 2;
          const barTop = kVal >= 0 ? yAt(kVal) : zeroY;
          const barHeight = Math.max(2, Math.abs(yAt(kVal) - zeroY));
          const isSelected = selected?.report_date === point.report_date;
          const fill = kVal === 0 ? "var(--ink-3)" : kVal > 0 ? "var(--chart-blue)" : "var(--chart-rose)";
          return (
            <rect
              key={`${point.report_date}-${idx}`}
              x={x}
              y={barTop}
              width={barW}
              height={barHeight}
              rx="3"
              fill={fill}
              opacity={isSelected ? 1 : 0.72}
              tabIndex={0}
              onMouseEnter={() => setActiveDate(point.report_date)}
              onFocus={() => setActiveDate(point.report_date)}
              aria-label={`${point.report_date} · 净仓 ${formatContracts(point.managed_money_net)}`}
            >
              <title>{`${point.report_date}：净仓 ${formatContracts(point.managed_money_net)}（周变动 ${formatSignedContracts(point.managed_money_net_change)}）`}</title>
            </rect>
          );
        })}

        {xTickIndices.map((idx, pos) => {
          const x = padLeft + idx * slotW + slotW / 2;
          return (
            <text
              key={`cot-x-${idx}`}
              x={x}
              y={height - 10}
              textAnchor={pos === 0 ? "start" : pos === xTickIndices.length - 1 ? "end" : "middle"}
              fill="var(--ink-3)"
              fontSize="13"
            >
              {formatShortDateLabel(validPoints[idx].report_date)}
            </text>
          );
        })}
      </svg>

      <div className="market-funds-chart-readout fa-num">
        {selected ? (
          <>
            <span>报告日 {selected.report_date}</span>
            <strong>净仓 {formatContracts(selected.managed_money_net)}</strong>
            <span style={{ color: deltaColor(selected.managed_money_net_change) }}>
              周变动 {formatSignedContracts(selected.managed_money_net_change)}
            </span>
            <span>多头 {formatContracts(selected.managed_money_long)}</span>
            <span>空头 {formatContracts(selected.managed_money_short)}</span>
            <span>总持仓 {formatContracts(selected.open_interest)}</span>
          </>
        ) : null}
      </div>

    </div>
  );
}

function WeekChange({ value, max, unit }: { value: number | null; max: number; unit: "吨" | "张" }) {
  const text = unit === "吨" ? formatSignedTonnes(value) : formatSignedContracts(value);
  return <span className="position-week" style={{ color: deltaColor(value) }}>
    {value !== null && <span className="position-scale" aria-hidden="true">
      <i style={{ width: max ? Math.abs(value) / max * 50 + "%" : 0, [value < 0 ? "right" : "left"]: "50%" }} />
    </span>}
    {text}
  </span>;
}

function GldHistory({ points }: { points: MarketEtfHistoryPoint[] }) {
  const max = Math.max(...points.map(p => Math.abs(p.weekly_change_tonnes ?? 0)));
  return <div className="position-history">
    <table aria-label="GLD 逐日持仓">
      <thead><tr><th>观测日</th><th>持仓量</th><th>日变动</th><th>周变动</th></tr></thead>
      <tbody>{[...points].reverse().map(p => <tr key={p.observation_date}>
        <th scope="row">{p.observation_date}</th>
        <td>{formatTonnes(p.holdings_tonnes)}</td>
        <td style={{ color: deltaColor(p.daily_change_tonnes) }}>{formatSignedTonnes(p.daily_change_tonnes)}</td>
        <td><WeekChange value={p.weekly_change_tonnes} max={max} unit="吨" /></td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function CotHistory({ points }: { points: MarketCotHistoryPoint[] }) {
  const max = Math.max(...points.map(p => Math.abs(p.managed_money_net_change ?? 0)));
  return <div className="position-history">
    <table aria-label="CFTC 逐周持仓">
      <thead><tr><th>截数日</th><th>多头</th><th>空头</th><th>净仓</th><th>净仓周变动</th><th>总持仓</th></tr></thead>
      <tbody>{[...points].reverse().map(p => <tr key={p.report_date}>
        <th scope="row">{p.report_date}</th>
        <td>{formatContracts(p.managed_money_long)}</td>
        <td>{formatContracts(p.managed_money_short)}</td>
        <td>{formatContracts(p.managed_money_net)}</td>
        <td><WeekChange value={p.managed_money_net_change} max={max} unit="张" /></td>
        <td>{formatContracts(p.open_interest)}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function FundDisclosure({ fund }: { fund: MarketEtfFundSummary }) {
  const available = fund.status !== "unavailable" && fund.holdings_tonnes !== null;
  return <div className="position-source-row">
    <strong>{fund.ticker} · {fund.fund_name}</strong>
    {available && <>
      <span>{fund.observation_date ?? "观测日未提供"}</span>
      {fund.ticker !== "GLD" && <span>{formatTonnes(fund.holdings_tonnes)} · 日变动 {formatSignedTonnes(fund.daily_change_tonnes)} · 周变动 {formatSignedTonnes(fund.weekly_change_tonnes)}</span>}
      {fund.previous_date && <span>前值日 {fund.previous_date}</span>}
      {fund.weekly_anchor_date && <span>周比较日 {fund.weekly_anchor_date}</span>}
      {fund.total_net_assets_usd !== null && <span>总净资产 {fund.total_net_assets_usd.toLocaleString("zh-CN")} 美元</span>}
      <span>{verificationBadgeLabel(fund.verification_status, "来源待核实")}</span>
    </>}
    <SourceRefLinks refs={fund.source_refs} fallbackText={fund.reason === "flow_result_unavailable"
      ? "本期没有可核验的官方持仓明细" : fund.reason ?? (available ? "未提供来源链接" : "暂无持仓记录")} />
  </div>;
}

function OverviewSources({ metric }: { metric: MarketMonitorMetric }) {
  return <div className="position-source-row">
    <strong>行情总览 · {metric.key}</strong>
    <span>{metric.latest_date ?? "观测日未提供"}</span>
    {metric.snapshot_id && <span>快照 {metric.snapshot_id}</span>}
    {metric.source_refs?.map((ref, index) => {
      const url = safeExternalUrl(ref);
      return url && <a key={url} className="v338-text-link" href={url} target="_blank" rel="noopener noreferrer">
        {new URL(url).hostname} <ExternalLink size={12} aria-label={`原始来源 ${index + 1}`} />
      </a>;
    })}
  </div>;
}

export function MarketFundsSection({
  onRefreshMonitor,
  metrics,
  sourceTrace = [],
}: {
  onRefreshMonitor?: () => void;
  metrics: MarketMonitorMetric[];
  sourceTrace?: MarketMonitorSourceTraceItem[];
}) {
  const location = useLocation();
  const { data, isLoading, isRefreshing, error, refetch } = useMarketFunds();
  const navigate = useNavigate();
  const requested = new URLSearchParams(location.search).get("cot");
  const activeReportType = requested === "futures_only" || requested === "combined"
    ? requested : data?.cot.default_report_type ?? "combined";

  function setSelectedReportType(type: MarketCotReportType) {
    const params = new URLSearchParams(location.search);
    params.set("cot", type);
    navigate({ search: params.toString(), hash: location.hash }, { replace: true, state: location.state });
  }

  const [showCharts, setShowCharts] = useState(false);
  const funds = data?.etf.funds ?? [];
  const gld = funds.find(f => f.ticker === "GLD");
  const iau = funds.find(f => f.ticker === "IAU");
  const report = data?.cot.reports[activeReportType];
  const cot = report && report.status !== "unavailable" ? report : null;
  const gldFund = gld && gld.status !== "unavailable" && gld.holdings_tonnes !== null ? gld : null;
  const gldMetric = findMetric(metrics, "GLD_HOLDINGS");
  const cotMetric = findMetric(metrics, "COT_GOLD_NET");
  // Never mix an overview level with a change or a date from the disclosures.
  const gldOverview = !gldFund && isDisplayable(gldMetric) && gldMetric.unit === "tonnes" ? gldMetric : null;
  const cotOverview = !data && activeReportType === "futures_only" && isDisplayable(cotMetric)
    && cotMetric.unit === "contracts" ? cotMetric : null;
  const gldDate = gldFund?.observation_date ?? gldOverview?.latest_date;
  const cotDate = cot?.report_date ?? cotOverview?.latest_date;
  const gldWeek = gldOverview ? changeNumber(gldOverview.one_week_change) : gldFund?.weekly_change_tonnes;
  const cotWeek = cotOverview ? changeNumber(cotOverview.one_week_change) : cot?.managed_money_net_change;
  const gldHistory = useMemo(() => data?.etf.history.filter(p => p.ticker === "GLD") ?? [], [data]);
  const cotHistory = report?.history ?? [];
  const gldEnd = gldHistory[gldHistory.length - 1]?.observation_date;
  const lastCot = cotHistory[cotHistory.length - 1];
  const cotEnd = lastCot?.report_date;
  const previousCot = cot?.previous_report_date ? cotHistory.find(p => p.report_date === cot.previous_report_date) : null;
  const loading = isLoading && !data;
  const showReportLevels = cot && (!cotDate || cotEnd !== cotDate ||
    lastCot?.managed_money_long !== cot.managed_money_long || lastCot?.managed_money_short !== cot.managed_money_short ||
    lastCot?.open_interest !== cot.open_interest);
  const warnings = [...new Set([...(data?.warnings ?? []), ...(report?.warnings ?? [])])];
  const noEtf = warnings.includes("official_etf: flow_result_unavailable");
  const otherWarnings = warnings.filter(w => w !== "official_etf: flow_result_unavailable");
  const label = activeReportType === "combined" ? "期货与期权合并" : "仅期货";

  return (
    <div className="market-funds-workspace" data-testid="market-funds-workspace">
      <section className="position-sheet" aria-label="黄金持仓对比">
        <header className="position-header">
          <h2>黄金持仓对比</h2>
          <FAStatusPill tone={error ? "warn" : data ? availabilityTone(data.status) : "info"}>
            {loading ? "读取中" : error ? data ? "刷新失败 · 保留上次持仓" : "持仓读取失败"
              : data ? availabilityLabel(data.status) : "暂无数据"}
          </FAStatusPill>
          {!showCharts && (gldHistory.length > 0 || cotHistory.length > 0) &&
            <span className="position-legend">周变动条按各表独立缩放，向右增加，向左减少</span>}
          <div className="v338-seg position-tools" role="group" aria-label="持仓历史视图">
            <button type="button" className={!showCharts ? "active" : ""} aria-pressed={!showCharts} onClick={() => setShowCharts(false)}>逐期对比</button>
            <button type="button" className={showCharts ? "active" : ""} aria-pressed={showCharts} onClick={() => setShowCharts(true)}>持仓走势</button>
          </div>
          <button type="button" className="v338-btn v338-btn-sm" onClick={() => { onRefreshMonitor?.(); refetch(); }} disabled={isLoading || isRefreshing}>
            <RefreshCw size={13} aria-hidden="true" className={isRefreshing ? "animate-spin" : undefined} />
            {isRefreshing ? "正在刷新" : "刷新持仓"}
          </button>
        </header>
        {error && <p role="alert" className="position-warning">{readableWarning(error.message)}</p>}
        {otherWarnings.map(w => <p className="position-warning" role="status" key={w}>{readableWarning(w)}</p>)}
        <div className="position-columns">
          <section aria-label="黄金 ETF 持仓">
            <header className="position-heading">
              <h3>SPDR GLD 黄金持仓</h3>
              <span>{gldOverview ? "行情总览" : "持仓披露"} · {gldDate ?? "观测日未提供"}</span>
            </header>
            <p className="position-reading" data-direction={gldWeek != null && gldWeek !== 0 ? (gldWeek > 0 ? "up" : "down") : undefined}><b>{gldOverview ? "总览" : "结论"}</b>
              {loading && !gldOverview ? "正在读取持仓…" : !gldDate || gldWeek == null ? "缺少观测日或周变动，暂不判断增减。"
                : `GLD 黄金持仓较上周${gldWeek > 0 ? "增加" : gldWeek < 0 ? "减少" : "持平"}。`}
            </p>
            <dl className="position-metrics">
              <div><dt>持仓量</dt><dd>{gldOverview ? formatTonnes(changeNumber(gldOverview.latest_value)) : formatTonnes(gldFund?.holdings_tonnes)}</dd></div>
              <div><dt>周变动</dt><dd style={{ color: deltaColor(gldWeek) }}>
                {gldOverview ? overviewChange(gldOverview) : formatSignedTonnes(gldWeek)}
              </dd></div>
              <div><dt>日变动</dt><dd style={{ color: deltaColor(gldFund?.daily_change_tonnes) }}>{formatSignedTonnes(gldFund?.daily_change_tonnes)}</dd></div>
            </dl>
            <p className="position-context">
              {gldOverview || noEtf ? <span className="position-caution">本期 GLD 官方明细未核验</span>
                : gldFund ? verificationBadgeLabel(gldFund.verification_status, "持仓来源待核实")
                : loading ? "正在读取持仓" : "暂无 GLD 持仓观测"}
              {iau && (iau.status === "unavailable" ? " · IAU 暂无数据" : ` · IAU ${formatTonnes(iau.holdings_tonnes)}（${iau.observation_date ?? "日期未提供"}）`)}
            </p>
            <div className="position-subhead">
              <h4>GLD 历史披露{showCharts && " · 吨"}</h4>
              {gldEnd && <span className={gldDate && gldEnd !== gldDate ? "position-caution" : ""}>截至 {gldEnd} · {gldHistory.length} 期</span>}
            </div>
            {!gldHistory.length ? <p className="position-empty">{loading ? "正在读取 GLD 历史" : "暂无 GLD 历史披露"}</p>
              : showCharts ? <GldHoldingsTrendChart history={gldHistory} isLoading={loading} />
              : <GldHistory points={gldHistory} />}
            <p className="position-context"><b>怎么看</b>吨数增加代表 GLD 增持黄金。观测日不连续时，日变动以披露值为准。</p>
          </section>

          <section aria-label="CFTC 管理基金持仓">
            <header className="position-heading">
              <h3>CFTC · COMEX 黄金管理基金</h3>
              <div className="v338-seg" role="group" aria-label="CFTC 报告口径切换">
                {(["combined", "futures_only"] as const).map(type =>
                  <button type="button" key={type} aria-pressed={activeReportType === type} className={activeReportType === type ? "active" : ""}
                    onClick={() => setSelectedReportType(type)}>
                    {type === "combined" ? "期货与期权合并" : "仅期货"}
                  </button>)}
              </div>
            </header>
            <p className="position-reading" aria-live="polite" data-direction={cotWeek != null && cotWeek !== 0 ? (cotWeek > 0 ? "up" : "down") : undefined}>
              <b>{error && cot ? "上次读数" : cot?.freshness_status === "stale" || cot?.freshness_status === "lagging" ? "历史持仓" : "结论"}</b>
              {loading ? "正在读取持仓…" : cot?.report_date ? cotReading(cot, previousCot) : "缺少对应周报，暂不判断多空方向。"}
            </p>
            <dl className="position-metrics">
              <div><dt>管理基金净仓</dt><dd>{cotOverview ? formatContracts(changeNumber(cotOverview.latest_value)) : formatContracts(cot?.managed_money_net)}</dd></div>
              <div><dt>净仓周变动</dt><dd style={{ color: deltaColor(cotWeek) }}>
                {cotOverview ? overviewChange(cotOverview) : formatSignedContracts(cotWeek)}
              </dd></div>
              <div><dt>市场总持仓周变动</dt><dd style={{ color: deltaColor(cot?.open_interest_change) }}>{formatSignedContracts(cot?.open_interest_change)}</dd></div>
            </dl>
            <p className="position-context">
              {cot ? <>截数 {cotDate ?? "日期未提供"}{cot.previous_report_date && ` · 上期 ${cot.previous_report_date}`}
                {previousCot?.managed_money_net_change != null && <> 净仓周变动 <span style={{ color: deltaColor(previousCot.managed_money_net_change) }}>{formatSignedContracts(previousCot.managed_money_net_change)}</span></>}
                {" · "}<span className={cot.freshness_status === "fresh" ? "" : "position-caution"}>{freshnessLabel(cot.freshness_status)}</span></>
                : cotOverview ? `仅期货 · 行情总览 ${cotDate ?? "日期未提供"}` : loading ? "正在读取持仓" : `${label}口径暂无本期报告`}
            </p>
            <div className="position-subhead">
              <h4>{showCharts ? "净仓走势 · 千张" : "多空持仓拆解"}</h4>
              {cotEnd && <span className={cotDate && cotEnd !== cotDate ? "position-caution" : ""}>截至 {cotEnd} · {cotHistory.length} 期</span>}
            </div>
            {!cotHistory.length ? <p className="position-empty">{loading ? "正在读取 CFTC 历史" : "暂无该口径的历史报告"}</p>
              : showCharts ? <CftcNetPositionChart key={activeReportType} report={report ?? null} isLoading={loading} />
              : <CotHistory points={cotHistory} />}
            {cot && <div className="position-context position-latest">
              {showReportLevels && <>
                <span>本期多头 <b>{formatContracts(cot.managed_money_long)}</b></span>
                <span>空头 <b>{formatContracts(cot.managed_money_short)}</b></span>
                <span>市场总持仓 <b>{formatContracts(cot.open_interest)}</b></span>
              </>}
              <SourceRefLinks refs={cot.source_refs} fallbackText="CFTC 周报" />
            </div>}
            <p className="position-context"><b>怎么看</b>净仓＝多头－空头，正为净多，负为净空。净仓上升更偏多，下降更偏空。总持仓只看规模。</p>
          </section>
        </div>
        <ResearchDetails label="核对基金披露、报告口径和原始来源" className="position-sources">
          {gldOverview && <OverviewSources metric={gldOverview} />}
          {funds.map(fund => <FundDisclosure key={fund.ticker} fund={fund} />)}
          {cotOverview && <OverviewSources metric={cotOverview} />}
          {report && <div className="position-source-row">
            <strong>CFTC · {label}</strong>
            <span>截数日 {report.report_date ?? "未提供"}</span>
            <span>周二截数，通常周五公布，与 ETF 观测日可能不同。</span>
            {report.as_of && <span>快照时间 {researchTime(report.as_of)}</span>}
            <SourceRefLinks refs={report.source_refs} fallbackText="未提供来源链接" />
          </div>}
          {sourceTrace.length > 0 && <SourceTracePanel sourceTrace={sourceTrace} />}
        </ResearchDetails>
      </section>
      <div className="market-sub-footer-links">
        <Link className="market-rail-link" to={`${location.pathname}${location.search}#market-overview`}>核对行情总览中的 GLD 与仅期货持仓 →</Link>
        <Link className="market-rail-link" to="/cme-options">查看 CME 期权结构 →</Link>
      </div>
    </div>
  );
}
