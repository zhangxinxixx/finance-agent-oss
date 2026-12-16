import { getSubNavSections } from "../app/navigation";

/** Navigation only: these destinations never select or compute market data. */
export const primaryNavigation = [
  ["home", "/dashboard", "首页"], ["market", "/market-monitor", "行情"],
  ["research", "/dashboard/analysis", "研究"], ["cme", "/cme-options", "CME 期权"],
  ["strategy", "/strategy", "策略"], ["reports", "/reports", "报告"],
] as const;
export const researchNavigation = getSubNavSections("research")
  .flatMap(section => section.items.map(item => [item.to, item.label] as const));
export const systemNavigation = [
  ["/review-center", "人工复核"], ["/data-ingestion", "数据接入"], ["/scheduler", "调度中心"],
  ["/system-health", "系统健康"], ["/processing-monitor", "加工监控"], ["/agent-tasks", "智能体任务"],
  ["/settings", "系统设置"], ["/settings/audit", "审计日志"], ["/settings/llm-audit", "模型调用审计"],
] as const;
export const marketNavigation = [["overview", "行情总览"], ["cross-asset", "跨资产"], ["odds", "市场赔率"]] as const;
const marketSections = { overview: "market-overview", "cross-asset": "market-cross-asset", odds: "market-odds" } as const;
export type MarketSection = keyof typeof marketSections;
const within = (pathname: string, root: string) => pathname === root || pathname.startsWith(`${root}/`);
const canonicalPath = (pathname: string) => pathname.replace(/\/+$/, "") || "/";
export function researchDestination(pathname: string): string | undefined {
  const path = canonicalPath(pathname);
  if (within(path, "/gold-mainlines") || within(path, "/oil-geopolitics")) return "/dashboard/analysis";
  if (within(path, "/global-risk")) return "/rates-dollar";
  if (within(path, "/intel")) return "/event-flow";
  if (within(path, "/knowledge-base")) return "/knowledge";
  if (path === "/feishu-monitor") return "/event-flow";
  return researchNavigation.find(([root]) => within(path, root))?.[0];
}
export function systemDestination(pathname: string): string | undefined {
  const path = canonicalPath(pathname);
  if (within(path, "/data-sources")) return "/data-ingestion";
  if (path === "/scheduler/processing-monitor") return "/processing-monitor";
  return [...systemNavigation].sort((a, b) => b[0].length - a[0].length).find(([root]) => within(path, root))?.[0];
}
export function navigationGroup(pathname: string): string | undefined {
  const path = canonicalPath(pathname);
  if (researchDestination(path)) return "research";
  if (systemDestination(path)) return "system";
  return primaryNavigation.find(([group, root]) => group === "home" ? path === root : within(path, root))?.[0];
}
export function currentMarketSection(location: { search: string; hash: string }): MarketSection | undefined {
  const hash = location.hash.slice(1);
  if (hash) return marketNavigation.find(([key]) => marketSections[key] === hash)?.[0];
  const tab = new URLSearchParams(location.search).get("tab");
  return marketNavigation.find(([key]) => key === tab)?.[0] ?? (tab ? undefined : "overview");
}
export function marketDestination<T>(location: { search: string; state: T }, section: MarketSection) {
  const params = new URLSearchParams(location.search);
  params.set("tab", section);
  return { to: { pathname: "/market-monitor", search: `?${params.toString()}`, hash: `#${marketSections[section]}` }, state: location.state };
}

export function savedSystemDestination(location: { search: string; hash: string }, pathname: string, sourceId?: string) {
  const params = new URLSearchParams(location.search);
  if (sourceId) params.set("source_id", sourceId);
  return { pathname, search: params.toString(), hash: location.hash };
}

/** Preserve the selected edition and other query state when following a saved workspace URL. */
export function mergedWorkspaceDestination(location: { pathname: string; search: string; hash: string }) {
  const params = new URLSearchParams(location.search);
  const path = canonicalPath(location.pathname);
  let pathname = "/dashboard/analysis";
  let hash = location.hash;
  if (path === "/intel" || path === "/feishu-monitor") {
    pathname = "/event-flow";
    if (!params.has("tab")) params.set("tab", "live");
  } else if (path === "/global-risk") {
    pathname = "/rates-dollar";
    if (!params.has("section")) params.set("section", "liquidity");
  } else {
    const section = params.get("section");
    const topic = params.get("topic");
    if (!hash) {
      if (path === "/oil-geopolitics") hash = "#topic-" + (topic || "oil");
      else if (section === "report") hash = "#research-fulltext";
      else if (section === "evidence") hash = "#gold-levels";
      else if (section === "themes" || (!section && topic)) hash = "#topic-" + (topic || "dollar");
      else hash = "#research-overview";
    }
    params.delete("section");
    params.delete("topic");
  }
  return { pathname, search: params.toString(), hash };
}
