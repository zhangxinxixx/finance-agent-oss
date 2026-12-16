import type { FAStatusTone } from "@/components/shared/FAStatusPill";
import { readerSource } from "@/lib/readerLabels";
import { validResearchTimestamp } from '@/adapters/researchEvidence';

/** Calendar syntax and presentation only; never infer freshness or business eligibility. */
export function researchDate(value: unknown): string | null {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
    && validResearchTimestamp(`${value}T00:00:00Z`) ? value : null;
}
export function researchTime(value: unknown): string {
  if (value == null || value === '') return '未提供';
  const day = researchDate(value);
  if (day) return `${day}（仅日期）`;
  if (!validResearchTimestamp(value)) return '时间待核验';
  return `${new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).format(new Date(value)).replace(/\//g, '-')} 北京时间`;
}
export const researchQuality = (value: string) => ({ passed: '通过', partial: '部分可用', failed: '未通过', unknown: '待核验', unavailable: '资料暂缺', available: '可读', fresh: '当前', stale: '已过期' }[value] ?? '待核验');
export const researchHorizon = (value: string | null) => value == null ? '未提供' : ({ short: '短期', long: '长期', short_term: '短期', long_term: '长期', intraday: '日内', medium: '中期' }[value] ?? value);
export const researchResponse = (value: string | null) => value == null ? '资料暂缺' : ({ confirmed: '已确认', not_realized: '未兑现', contradicted: '价格背离', mixed: '分歧', unknown: '待核验' }[value] ?? value);

/** Presentation of supplied values only; these helpers do not calculate strategy. */
export function changeTone(value: number | null | undefined, verified = true): FAStatusTone {
  if (!verified || value == null || !Number.isFinite(value)) return "dim";
  return value > 0 ? "up" : value < 0 ? "down" : "neutral";
}

export function biasPresentation(bias: string | null): { label: string; tone: FAStatusTone } {
  return ({ bullish: { label: "偏多", tone: "up" }, bearish: { label: "偏空", tone: "down" },
    neutral: { label: "中性", tone: "neutral" }, mixed: { label: "多空分歧", tone: "warn" },
  } as Record<string, { label: string; tone: FAStatusTone }>)[bias?.toLowerCase() ?? ""] ?? { label: "方向待核验", tone: "warn" };
}

export function scenarioTone(name: string): FAStatusTone {
  if (/^(?:上行|向上|上涨|up\b)/i.test(name.trim())) return "up";
  if (/^(?:下行|向下|下跌|down\b)/i.test(name.trim())) return "down";
  return "warn";
}

export function goldSourceLabel(source: string | null | undefined): string {
  if (source?.startsWith("twelvedata_")) {
    const frame = source.match(/_(5m|15m|1h|4h|1d)$/)?.[1];
    const label = ({ "5m": "5分钟", "15m": "15分钟", "1h": "1小时", "4h": "4小时", "1d": "日线" } as Record<string, string>)[frame ?? ""];
    return label ? `Twelve Data · ${label}现货K线` : "Twelve Data 行情";
  }
  if (source === "jin10_mcp_realtime") return "金十现货报价";
  if (source === "treasury_rates") return "美国财政部";
  if (source === "cnbc") return "CNBC";
  if (source === "spdr_gld") return "SPDR Gold Shares 官方持仓";
  if (source === "ssga_gld") return "SSGA / SPDR GLD 官方披露";
  return readerSource(source);
}
