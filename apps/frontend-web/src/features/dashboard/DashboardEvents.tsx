import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { fetchGoldFlash } from "@/adapters/goldFlash";
import { fetchEventFlowOverviewView } from "@/adapters/eventFlow";
import { GoldFlashArticle, GoldFlashEmpty, GoldFlashNotice, GoldFlashSources } from "@/components/event-flow/GoldFlashArticle";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { StatusPill } from "@/components/ui/primitives";

export const flashKey = ["event-flow", "gold-briefs"];
export const overviewKey = ["event-flow-overview"];

// The summary comes from a separate batch. Read it only on request.
function MarketEventSummary() {
  const overview = useQuery({
    queryKey: overviewKey,
    queryFn: ({ signal }) => fetchEventFlowOverviewView({ signal }, "summary"),
    staleTime: 60_000,
    retry: false,
  });
  if (overview.isError || overview.data?.status === "error") return <p role="alert">
    市场事件读取失败。<button type="button" className="v338-text-link" onClick={() => void overview.refetch()}>重读市场事件</button>
  </p>;
  if (overview.isPending) return <p role="status">正在读取市场事件摘要…</p>;
  const brief = overview.data.brief_summary;
  if (overview.data.status === "unavailable" || !brief || brief.status === "unavailable") return <p>没有可用的事件摘要。</p>;
  const summary = brief.summary || brief.headline;
  return <>
    <div className="home-meta">
      {overview.data.updated_at && <span>事件批次 · {researchTime(overview.data.updated_at)}</span>}
      {overview.data.status === "partial" && <StatusPill tone="warn">部分可用</StatusPill>}
      {brief.verificationStatus === "single_source" && <StatusPill tone="warn">单一来源 · 待核实</StatusPill>}
      {brief.verificationStatus === "unverified" && <StatusPill tone="warn">事件未证实</StatusPill>}
      {brief.pricingStatus && <span>{brief.pricingStatus}</span>}
    </div>
    <p>{!/[一-鿿]/.test(summary) && <strong>原文标题　</strong>}{summary}</p>
    {brief.counts && <p className="home-meta">全批候选 {brief.counts.candidateEventCount} · 已核 {brief.counts.confirmedEventCount} · 未确认风险 {brief.counts.unconfirmedRiskCount}</p>}
  </>;
}

export function DashboardEvents({ editionId, children }: { editionId: string | null; children?: ReactNode }) {
  const panel = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!panel.current || visible) return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setVisible(true);
    }, { rootMargin: "140px" });
    observer.observe(panel.current);
    return () => observer.disconnect();
  }, [visible]);
  const flash = useQuery({
    queryKey: flashKey,
    queryFn: ({ signal }) => fetchGoldFlash(signal),
    enabled: visible,
    staleTime: 60_000,
    retry: false,
  });
  const edition = flash.isError ? undefined : flash.data;
  const items = edition && (edition.status === "available" || edition.status === "partial") ? edition.items : [];
  return <aside ref={panel} className="v338-panel home-context home-events">
    <div className="home-section-head">
      <h2>黄金市场快讯 {edition?.as_of && <small>采集于 {researchTime(edition.as_of)}</small>}</h2>
      <Link className="v338-text-link" to="/event-flow?tab=live">全部快讯{items.length > 0 && `（${items.length}）`} <ArrowRight size={13} /></Link>
    </div>
    {flash.isError ? <p role="alert">快讯读取失败。<button type="button" className="v338-text-link" onClick={() => void flash.refetch()}>重读快讯</button></p>
      : !edition ? (flash.isFetching && <p role="status">正在读取黄金快讯…</p>)
      : <>
        <GoldFlashNotice edition={edition} />
        {items.length ? <GoldFlashArticle item={items[0]} heading="h3" /> : <p><GoldFlashEmpty status={edition.status} /></p>}
        <GoldFlashSources edition={edition} />
        {edition.fomc && <Link className="v338-text-link" to="/event-flow?tab=live">美联储议息 · {edition.fomc.headline}</Link>}
      </>}
    {children}
    <div className="home-links">
      <ResearchDetails label="市场事件摘要"><MarketEventSummary /></ResearchDetails>
      <Link to={reportEditionLink("/dashboard/analysis#topic-oil", editionId)}>能源与地缘</Link>
      <Link to="/event-flow">事件与定价 <ArrowRight size={13} /></Link>
    </div>
  </aside>;
}
