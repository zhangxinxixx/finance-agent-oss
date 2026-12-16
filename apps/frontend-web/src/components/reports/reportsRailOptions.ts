export interface ReportFilters {
  reportTypes: string[];
  asset: string | null;
  status: string | null;
  dataSource: string | null;
  dateRange: string | null;
}

export const ASSET_OPTIONS = [
  { key: "all", label: "全部", color: "var(--brand)" },
  { key: "XAUUSD", label: "现货黄金（XAUUSD）", color: "#f59e0b" },
  { key: "OG", label: "黄金期权（OG）", color: "#10b981" },
  { key: "OIL", label: "原油", color: "#f97316" },
  { key: "FX", label: "外汇", color: "#8b5cf6" },
];

export const STATUS_OPTIONS = [
  { key: "published", label: "已发布" },
  { key: "unknown", label: "资格未知" },
  { key: "draft", label: "草稿" },
  { key: "review", label: "待复核" },
  { key: "archived", label: "已归档" },
];

export const DATE_RANGE_OPTIONS: [string, string][] = [
  ["1d", "今日"],
  ["7d", "近 7 天"],
  ["30d", "近 30 天"],
  ["all", "全部"],
];
