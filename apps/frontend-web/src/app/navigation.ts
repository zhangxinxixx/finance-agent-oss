export type PrimaryNavGroup =
  | "dashboard"
  | "market"
  | "research"
  | "cme"
  | "quant-strategy"
  | "reports"
  | "system";

export interface NavItem {
  id: string;
  to: string;
  label: string;
  group: PrimaryNavGroup;
  description?: string;
}

export interface SubNavSection {
  label: string;
  items: NavItem[];
}

export const PRIMARY_NAV_ITEMS: readonly NavItem[] = [
  { id: "dashboard", to: "/dashboard", label: "首页", group: "dashboard", description: "决策罗盘、主驱动与价格结构总览" },
  { id: "market", to: "/market-monitor", label: "行情", group: "market", description: "跨资产、政策预期、资金持仓、市场赔率与结构性需求" },
  { id: "research", to: "/dashboard/analysis", label: "研究", group: "research", description: "综合判断、宏观利率、事件与研究方法" },
  { id: "cme", to: "/cme-options", label: "CME 期权", group: "cme", description: "Daily Bulletin 全链、GEX 与墙位" },
  { id: "quant-strategy", to: "/strategy", label: "策略", group: "quant-strategy", description: "计划、确认条件、表现与风险" },
  { id: "reports", to: "/reports", label: "报告", group: "reports", description: "正式研报列表与同版阅读" },
] as const;

const RESEARCH_SUB_ITEMS: NavItem[] = [
  { id: "analysis", to: "/dashboard/analysis", label: "综合分析", group: "research", description: "23 条因素与多维因果链" },
  { id: "rates-dollar", to: "/rates-dollar", label: "宏观利率", group: "research", description: "实际利率、美元与 Fed 定价" },
  { id: "event-flow", to: "/event-flow", label: "事件与情报", group: "research", description: "快讯、日历、发布影响与验证" },
  { id: "knowledge", to: "/knowledge", label: "研究方法", group: "research", description: "框架字典与规则知识库" },
];

const MARKET_SUB_ITEMS: NavItem[] = [
  { id: "market-cross-asset", to: "/market-monitor#market-cross-asset", label: "跨资产监控", group: "market", description: "XAUUSD 与利率/美元同起点对比" },
  { id: "market-factors", to: "/market-monitor#market-factors", label: "因子分析", group: "market", description: "十维核心、完整因子、日周月变动与转多转空观察条件" },
  { id: "market-orderflow", to: "/market-monitor#market-orderflow", label: "黄金订单流", group: "market", description: "现货与永续的盘口、主动成交和前向检验" },
  { id: "market-policy", to: "/market-monitor#market-policy", label: "政策预期", group: "market", description: "FedWatch 隐含利率路径与 FOMC 分布" },
  { id: "market-funds", to: "/market-monitor#market-funds", label: "资金持仓", group: "market", description: "GLD ETF 持仓与 CFTC 持仓结构" },
  { id: "market-odds", to: "/market-monitor#market-odds", label: "市场赔率", group: "market", description: "外部事件赔率分布与来源核验" },
  { id: "market-structure", to: "/market-monitor#market-structure", label: "结构性需求", group: "market", description: "长期买盘与结构性供需边界" },
];

const RESEARCH_SHORTCUTS: NavItem[] = [
  { id: "energy", to: "/dashboard/analysis#topic-oil", label: "能源地缘", group: "research", description: "综合研究中的原油与地缘传导" },
  { id: "funding", to: "/rates-dollar?section=liquidity", label: "融资与信用", group: "research", description: "风险与资金、融资压力" },
  { id: "event-calendar", to: "/event-flow?tab=calendar", label: "事件日历", group: "research", description: "财经发布日程、前值、预期与实际" },
  { id: "event-news", to: "/event-flow?tab=live", label: "市场快讯", group: "research", description: "市场情报和消息来源" },
];

const REPORTS_SUB_ITEMS: NavItem[] = [
  { id: "reports-list", to: "/reports", label: "报告列表", group: "reports", description: "历史正式研究报告索引" },
];

const SYSTEM_SUB_ITEMS: NavItem[] = [
  { id: "system-health", to: "/system-health", label: "系统健康", group: "system", description: "监控快照、数仓新鲜度与 Grok 告警" },
  { id: "llm-audit", to: "/settings/llm-audit", label: "模型调用审计", group: "system", description: "受控调用摘要与任务关联" },
  { id: "scheduler", to: "/scheduler", label: "调度与 DAG", group: "system", description: "Dagster 工作流与调度总览" },
  { id: "processing-monitor", to: "/processing-monitor", label: "加工监控", group: "system", description: "各管线运行与延迟监控" },
  { id: "data-ingestion", to: "/data-ingestion", label: "数据接入", group: "system", description: "数据源健康与采集管理" },
  { id: "review-center", to: "/review-center", label: "研究复核", group: "system", description: "人工复核与质量闸门" },
  { id: "settings", to: "/settings", label: "系统设置", group: "system", description: "运行配置与参数查看" },
  { id: "settings-audit", to: "/settings/audit", label: "审计日志", group: "system", description: "模型与系统操作审计" },
];

const SUB_NAV_MAP: Partial<Record<PrimaryNavGroup, SubNavSection[]>> = {
  research: [{ label: "", items: RESEARCH_SUB_ITEMS }],
  system: [{ label: "", items: SYSTEM_SUB_ITEMS }],
};

export const ALL_COMMAND_ITEMS: readonly NavItem[] = [
  ...PRIMARY_NAV_ITEMS.filter((item) => item.group === "dashboard" || item.group === "market" || item.group === "cme" || item.group === "quant-strategy"),
  ...MARKET_SUB_ITEMS,
  ...RESEARCH_SUB_ITEMS,
  ...RESEARCH_SHORTCUTS,
  ...REPORTS_SUB_ITEMS,
  ...SYSTEM_SUB_ITEMS,
];

function normalizePath(pathname: string): string {
  return pathname.replace(/\/+$/, "") || "/";
}

function within(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/** Resolves the active primary navigation group from pathname, search, and hash. */
export function resolveNavGroup(pathname: string, _search = "", _hash = ""): PrimaryNavGroup {
  const path = normalizePath(pathname);

  if (path === "/" || path === "/dashboard") return "dashboard";
  if (within(path, "/dashboard/analysis") || within(path, "/gold-mainlines") || within(path, "/rates-dollar") || within(path, "/oil-geopolitics") || within(path, "/knowledge") || within(path, "/knowledge-base")) {
    return "research";
  }
  if (within(path, "/event-flow") || path === "/feishu-monitor" || within(path, "/intel") || within(path, "/global-risk")) return "research";
  if (within(path, "/market-monitor")) {
    return "market";
  }
  if (within(path, "/cme-options")) return "cme";
  if (within(path, "/strategy") || within(path, "/quant")) return "quant-strategy";
  if (within(path, "/reports")) return "reports";
  if (
    within(path, "/system-health") ||
    within(path, "/scheduler") ||
    within(path, "/processing-monitor") ||
    within(path, "/data-ingestion") ||
    within(path, "/data-sources") ||
    within(path, "/review-center") ||
    within(path, "/agent-tasks") ||
    within(path, "/settings")
  ) {
    return "system";
  }
  return "dashboard";
}

/** Returns grouped sub-navigation sections for the active primary group. */
export function getSubNavSections(group: PrimaryNavGroup): SubNavSection[] {
  return SUB_NAV_MAP[group] ?? [];
}

/** Checks whether a secondary navigation link matches the current router location. */
export function isSubNavActive(item: NavItem, location: { pathname: string; search: string; hash: string }): boolean {
  const path = normalizePath(location.pathname);

  if (item.id === "event-flow") {
    return within(path, "/event-flow") || path === "/feishu-monitor" || path === "/intel";
  }
  if (item.id === "knowledge") {
    return within(path, "/knowledge") || within(path, "/knowledge-base");
  }
  if (item.id === "settings-audit") {
    return within(path, "/settings/audit");
  }
  if (item.id === "settings") {
    return path === "/settings";
  }
  if (item.id === "scheduler") {
    return within(path, "/scheduler") || within(path, "/agent-tasks");
  }
  if (item.id === "data-ingestion") {
    return within(path, "/data-ingestion") || within(path, "/data-sources");
  }
  if (item.id === "reports-list") {
    return within(path, "/reports");
  }
  const targetPath = normalizePath(item.to.split("?")[0].split("#")[0]);
  return within(path, targetPath);
}
