import { Link, useLocation } from "react-router-dom";

const groups = [
  { title: "行情与定价", views: [
    { id: "market-cross-asset", label: "跨资产", tab: "cross-asset" },
    { id: "market-factors", label: "因子分析", tab: "factors" },
    { id: "market-pricing-chain", label: "定价链", tab: "pricing-chain" },
    { id: "market-overview", label: "市场总览", tab: "overview" },
    { id: "market-calendar", label: "事件日历", tab: "calendar" },
  ] },
  { title: "政策与赔率", views: [
    { id: "market-policy", label: "政策预期", tab: "policy" },
    { id: "market-odds", label: "市场赔率", tab: "odds" },
  ] },
  { title: "资金与需求", views: [
    { id: "market-funds", label: "资金持仓", tab: "funds" },
    { id: "market-structure", label: "结构性需求", tab: "structure" },
  ] },
  { title: "黄金订单流", views: [
    { id: "market-orderflow", label: "黄金订单流", tab: "orderflow" },
  ] },
];
export const MARKET_SECTIONS = groups.flatMap(group => group.views);

export function resolveMarketSection(hash = "", search = ""): string {
  const id = hash.replace(/^#/, "");
  if (id === "market-fedwatch") return "market-policy";
  if (MARKET_SECTIONS.some(section => section.id === id)) return id;
  const tab = new URLSearchParams(search).get("tab");
  return MARKET_SECTIONS.find(section => section.tab === (tab === "cross" ? "cross-asset" : tab))?.id ?? "market-cross-asset";
}

export function MarketSectionNav({ active }: { active: string }) {
  const location = useLocation();
  const group = groups.find(g => g.views.some(s => s.id === active))!;
  const params = new URLSearchParams(location.search);
  for (const key of ["tab", "chart", "policy_at", "policy_result_at", "meeting"]) params.delete(key);
  const base = location.pathname + (params.toString() ? "?" + params : "");
  return <div className="market-workspace-navigation">
    <nav className="market-terminal-nav" aria-label="行情工作区">
      {groups.map(g => <Link key={g.title} to={base + "#" + g.views[0].id}
        aria-current={g === group ? (g.views.length > 1 ? "true" : "page") : undefined}>{g.title}</Link>)}
    </nav>
    {group.views.length > 1 && <nav className="market-view-nav" aria-label={group.title}>
      {group.views.map(s => <Link key={s.id} to={base + "#" + s.id}
        aria-current={s.id === active ? "page" : undefined}>{s.label}</Link>)}
    </nav>}
  </div>;
}
