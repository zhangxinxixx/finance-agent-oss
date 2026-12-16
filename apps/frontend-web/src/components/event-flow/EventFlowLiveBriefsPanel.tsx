import { FomcBriefPanel } from "./FomcBriefPanel";
import { GoldFlashArticle, GoldFlashEmpty, GoldFlashNotice, GoldFlashSources } from "./GoldFlashArticle";
import type { GoldFlashEdition } from "@/adapters/goldFlash";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { researchTime } from "@/components/gold-workspace/goldPresentation";

export function EventFlowLiveBriefsPanel({ edition }: { edition: GoldFlashEdition }) {
  const items = edition.status === "available" || edition.status === "partial" ? edition.items : [];
  const record = <GoldFlashSources edition={edition} />;
  return <>{edition.fomc && <FomcBriefPanel brief={edition.fomc} />}
  <FACard className="event-flow-reading-card" title="黄金市场快讯" action={edition.as_of && <span className="event-flow-meta">采集批次更新于 <span className="event-flow-num">{researchTime(edition.as_of)}</span></span>}>
    <GoldFlashNotice edition={edition} />
    {items.length
      ? <div className="event-flow-reading">
          <p className="event-flow-meta">近 24 小时 · <span className="event-flow-num">{items.length}</span> 条</p>
          <div className="event-flow-articles">{items.map(item => <GoldFlashArticle key={item.id} item={item} />)}</div>
          {record}
        </div>
      : <>
          <FAEmptyState title={<GoldFlashEmpty status={edition.status} />}
            description="下一批采集完成后，可刷新查看。" />
          {record}
        </>}
  </FACard></>;
}
