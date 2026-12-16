import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { CrossAssetCalendar, CrossAssetEvent, CrossAssetKey, CrossAssetWindow } from "@/types/market-monitor";

export const CROSS_ASSETS: ReadonlyArray<{ key: CrossAssetKey; label: string; unit: string; color: string }> = [
  { key: "XAUUSD", label: "黄金现货", unit: "USD/oz", color: "var(--chart-1)" },
  { key: "DXY", label: "美元指数", unit: "index", color: "var(--chart-2)" },
  { key: "BRENT", label: "Brent 原油", unit: "USD/barrel", color: "var(--chart-3)" },
];
const DAY = 86_400_000;
const nonempty = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const sha256 = (value: unknown): value is string => typeof value === "string" && value.length === 64 && /^[0-9a-f]{64}$/i.test(value);

/** Calendar ordinal for plotting a day, never an invented publication clock. */
export function crossAssetDay(value: unknown): number | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const time = Date.parse(value);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value ? time / DAY : null;
}

function clockTime(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const parts = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-](\d{2}):(\d{2}))$/.exec(value);
  // Validate wall-clock components before Date.parse can normalize 24:00 to tomorrow.
  // Numeric offsets use hours 00–23 and minutes 00–59, like the clock itself.
  if (!parts || parts[0] !== value || crossAssetDay(parts[1]) === null
    || Number(parts[2]) > 23 || Number(parts[3]) > 59 || Number(parts[4]) > 59
    || (parts[5] !== undefined && (Number(parts[5]) > 23 || Number(parts[6]) > 59))) return null;
  const time = Date.parse(value);
  return Number.isFinite(time) ? time : null;
}

export function crossAssetBeijingTime(value: string | null | undefined): string {
  const time = clockTime(value);
  return time === null ? "时间未提供" : new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(time) + " 北京时间";
}

export interface CrossAssetPoint { date: string; day: number; raw: number; index: number; source: string; version: string }
export interface CrossAssetSeries {
  key: CrossAssetKey;
  label: string;
  unit: string;
  color: string;
  baseline: CrossAssetPoint | null;
  points: CrossAssetPoint[];
  segments: CrossAssetPoint[][];
  lineEligible: boolean;
  reason: string;
  reasonCode?: string;
}

/** Checks the response's declared window, rather than trusting the request label. */
export function crossAssetWindowError(history: MarketMonitorHistoryResponse, window: CrossAssetWindow): string | null {
  const start = crossAssetDay(history.window?.start_date);
  const end = crossAssetDay(history.window?.end_date);
  const asOf = clockTime(history.window?.as_of);
  if (history.timeframe !== window || start === null || end === null || end - start + 1 !== (window === "30D" ? 30 : 90)) {
    return "响应窗口与请求的精确天数不一致，已拒绝展示。";
  }
  if (asOf === null || end > Math.floor(asOf / DAY) || history.window?.date_basis !== "observation_date"
    || history.source_timeframe !== "1d" || !["native", "1d"].includes(history.resolution ?? "")) {
    return "窗口截至时间、日期口径或日线频率未核验，已拒绝展示。";
  }
  if (history.normalization_errors?.length) return history.normalization_errors.join("；");
  const dates = history.series.map(row => crossAssetDay(row.date));
  if (dates.some(day => day === null || day < start || day > end) || new Set(dates).size !== dates.length) {
    return "历史记录日期无效、重复或超出窗口，已拒绝展示。";
  }
  return null;
}

export function buildCrossAssetSeries(history: MarketMonitorHistoryResponse, key: CrossAssetKey): CrossAssetSeries {
  const asset = CROSS_ASSETS.find(item => item.key === key)!;
  const empty = (reason: string): CrossAssetSeries => ({ ...asset, baseline: null, points: [], segments: [], lineEligible: false, reason });
  const metadata = history.series_metadata?.[key];
  if (!metadata || !Array.isArray(metadata.observations)) return empty("缺少逐点资格、来源及版本，无法绘制。");
  if (metadata.field !== key || metadata.unit !== asset.unit) return empty("系列身份或原始单位不匹配，已拒绝该资产。");
  const start = crossAssetDay(history.window?.start_date)!;
  const end = crossAssetDay(history.window?.end_date)!;
  const observations = new Map<string, NonNullable<typeof metadata.observations>[number]>();
  const sources = new Set<string>();
  const symbols = new Set<string>();
  for (const observation of metadata.observations) {
    const day = crossAssetDay(observation?.date);
    if (day === null || day < start || day > end) return empty("观测日无效或超窗，未绘制。");
    if (observations.has(observation.date)) return empty("观测日重复，未绘制。");
    observations.set(observation.date, observation);
    if (observation.qualified !== true) continue;
    if (!nonempty(observation.source) || !sha256(observation.version_sha256)
      || observation.unit !== asset.unit || (metadata.source && metadata.source !== observation.source)) {
      return empty("来源身份、版本或单位缺失／不匹配，已拒绝该资产。");
    }
    const refVersion = observation.raw_ref?.version_sha256;
    if (Object.prototype.hasOwnProperty.call(observation.raw_ref ?? {}, "version_sha256")
      && (!sha256(refVersion) || refVersion !== observation.version_sha256)) return empty("逐点版本与来源引用错配，已拒绝该资产。");
    sources.add(observation.source);
    const symbol = observation.symbol ?? observation.provider_symbol;
    if (nonempty(symbol)) symbols.add(symbol);
    const declaredSymbol = metadata.symbol ?? metadata.provider_symbol;
    if (declaredSymbol && symbol !== declaredSymbol) return empty("源标的与系列标的错配，已拒绝该资产。");
  }
  if (sources.size > 1 || symbols.size > 1) return empty("同一系列包含不同来源或标的，已拒绝拼接。");
  const rows = [...history.series].sort((a, b) => a.date.localeCompare(b.date));
  const rowMap = new Map(rows.map(row => [row.date, row[key]]));
  for (const observation of observations.values()) {
    if (observation.qualified === true && (!finite(observation.value) || rowMap.get(observation.date) !== observation.value)) {
      return empty("逐点资格原值与绘图序列错配，已拒绝该资产。");
    }
  }
  for (const row of rows) {
    if (row[key] !== null && row[key] !== undefined && (observations.get(row.date)?.qualified !== true || !finite(row[key]))) {
      return empty("绘图原值没有匹配的合格来源记录，已拒绝该资产。");
    }
  }
  const first = rows.find(row => observations.get(row.date)?.qualified === true && finite(row[key]));
  if (!first) return empty("窗口内没有合格原值，缺数不补零。");
  const base = first[key] as number;
  if (base === 0) return empty("首个合格原值为零，无法定义起点指数；不改用其他日期。");
  const points: CrossAssetPoint[] = [];
  const segments: CrossAssetPoint[][] = [];
  let segment: CrossAssetPoint[] = [];
  const flush = () => { if (segment.length) segments.push(segment); segment = []; };
  for (const row of rows) {
    const observation = observations.get(row.date);
    const raw = row[key];
    if (!finite(raw) || observation?.qualified !== true) { flush(); continue; }
    // Only a drawing coordinate, not a return, factor, correlation or direction.
    const index = raw / base * 100;
    if (!Number.isFinite(index)) return empty("坐标无法表示，已拒绝该资产。");
    const point = { date: row.date, day: crossAssetDay(row.date)!, raw, index, source: observation.source!, version: observation.version_sha256! };
    // Even with a known calendar, do not bridge absent days or missing rows.
    if (segment.length && point.day - segment[segment.length - 1].day !== 1) flush();
    points.push(point);
    segment.push(point);
  }
  flush();
  if (metadata.actual_start !== points[0]?.date || metadata.actual_end !== points[points.length - 1]?.date) {
    return empty("系列合格日期范围与逐点记录错配，已拒绝该资产。");
  }
  const lineEligible = metadata.line_eligible === true && metadata.expected_calendar_known === true && metadata.calendar_status === "available";
  const gapLabels: Record<string, string> = {
    calendar_unavailable: "权威预期日历未提供",
    no_read_as_of_eligible_observations: "截至本次读取时间没有合格观测",
    value_missing_or_non_finite: "原值缺失或不是有限数值",
    unit_missing_or_mismatch: "来源单位缺失或不匹配",
    ohlc_missing_or_non_finite: "开高低收原值缺失或无效",
    invalid_ohlc_order: "开高低收顺序不合格",
    provider_timeframe_not_daily: "来源频率不是日线",
    ambiguous_daily_bar_boundaries: "日线边界存在歧义",
    query_cap_reached: "来源查询达到数量上限",
  };
  const gapLabel = gapLabels[metadata.gap_reason] ?? (metadata.gap_reason?.startsWith("quality_") ? "来源质量未通过" : "来源资格说明未提供或未识别");
  return { ...asset, baseline: points[0], points, segments, lineEligible,
    reasonCode: metadata.gap_reason,
    reason: lineEligible ? "允许连线；缺失值及缺少观测的日期处断开。" : `仅独立点：${metadata.expected_calendar_known !== true || metadata.calendar_status !== "available" ? "权威日历未知" : "后端未授予连线资格"}。${gapLabel}。` };
}

export interface CrossAssetMarker { event: CrossAssetEvent; day: number; date: string; timeLabel: string }
export function locateCrossAssetEvents(calendar: CrossAssetCalendar | null, startDate: string, endDate: string) {
  const markers: CrossAssetMarker[] = [];
  let excluded = 0;
  if (!calendar || !["ok", "available", "partial", "stale"].includes(calendar.status)) return { markers, excluded };
  const start = crossAssetDay(startDate)!;
  const end = crossAssetDay(endDate)!;
  for (const event of calendar.events) {
    const hasSource = event.source_refs.some(ref => ["source_ref", "source", "source_key", "source_url", "reference", "feed_key"].some(key => nonempty(ref[key])));
    const sourceDate = event.event_date ?? event.start_date;
    let date = sourceDate;
    let timeLabel = "仅事件日，时刻／时区未提供";
    const clock = clockTime(event.pub_time);
    if (event.time_precision !== "day" && clock !== null && nonempty(event.timezone)) {
      // A known instant is displayed and located in Beijing; date-only data never goes through Date().
      const bjt = new Date(clock + 8 * 3_600_000).toISOString().slice(0, 10);
      date = bjt;
      timeLabel = crossAssetBeijingTime(event.pub_time);
    }
    const day = crossAssetDay(date);
    if (day === null || !hasSource || !event.title || !event.time_precision) { excluded++; continue; }
    if (day < start || day > end) continue;
    markers.push({ event, day, date: date!, timeLabel });
  }
  markers.sort((a, b) => a.day - b.day || a.event.title.localeCompare(b.event.title));
  return { markers, excluded };
}
