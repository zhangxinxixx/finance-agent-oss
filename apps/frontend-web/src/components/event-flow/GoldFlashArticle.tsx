import { ExternalLink } from "lucide-react";
import type { GoldFlashEdition, GoldFlashItem } from "@/adapters/goldFlash";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";

function signedPct(value: number) {
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

export function GoldFlashArticle({ item, heading: Heading = "h2" }: { item: GoldFlashItem; heading?: "h2" | "h3" }) {
  const window = item.market_window;
  return <article className="event-flow-article">
    <div className="event-flow-meta event-flow-byline">
      <span className="event-flow-field">{item.topic}</span>
      <time dateTime={item.published_at}>{researchTime(item.published_at)}</time>
      <a className="underline underline-offset-2" href={item.url} target="_blank" rel="noreferrer" aria-label={`查看${item.publisher}来源链接：${item.title}`}>
        {item.publisher}<ExternalLink size={12} aria-hidden="true" />
      </a>
      {item.evidence_scope === "headline_or_feed_excerpt" && <span>依据标题或摘要</span>}
    </div>
    <Heading className="event-flow-lead">{item.title}</Heading>
    <dl className="event-flow-fields">
      <dt className="event-flow-field">黄金关联</dt>
      <dd className="event-flow-body">{item.analysis}</dd>
      <dt className="event-flow-field">核验条件</dt>
      <dd className="event-flow-body">{item.verification}</dd>
      <dt className="event-flow-field">同期金价</dt>
      <dd className="event-flow-body">{window
        ? <>30 分钟 · <span className="event-flow-num">{window.open_price.toFixed(2)}</span> → <span className="event-flow-num">{window.end_price.toFixed(2)}</span> 美元/盎司（<span className="event-flow-num">{signedPct(window.change_pct)}</span>）</>
        : "缺少完整的 30 分钟行情窗口"}</dd>
    </dl>
    {(window || item.original_title || item.evidence_scope || item.evidence_quote) && <ResearchDetails label="查看来源与观测依据">
      {item.evidence_scope && <p className="event-flow-muted">来源材料 · {item.evidence_scope === "official_document_excerpt" ? "官方文件摘录" : "标题或消息源摘要"}</p>}
      {item.original_title && <p className="event-flow-body">{item.original_title}</p>}
      {item.evidence_quote && item.evidence_quote !== item.original_title && <blockquote className="event-flow-muted">{item.evidence_quote}</blockquote>}
      {window && <p className="event-flow-muted">XAUUSD · {goldSourceLabel(window.source)} · {researchTime(window.start)} 至 {researchTime(window.end)}。从发布前最近的完整 5 分钟收盘起算，同期变化也可能受其他事件影响。</p>}
    </ResearchDetails>}
  </article>;
}

export function GoldFlashNotice({ edition }: { edition: GoldFlashEdition }) {
  return edition.status === "partial" && <p role="status" className="event-flow-note">{edition.last_attempt
      ? `显示最近一次整理完成的快讯。这次检查在 ${researchTime(edition.last_attempt.as_of)}。`
      : edition.items.length ? "本批自动整理不可用，以下为规则解读。" : "本批自动整理不可用，暂无可读快讯。"}</p>;
}

export function GoldFlashEmpty({ status }: Pick<GoldFlashEdition, "status">) {
  return status === "partial" ? null : status === "stale" ? "上一批快讯已过期" : status === "unavailable" ? "尚无已发布的黄金快讯" : "近 24 小时暂无符合条件的黄金快讯";
}

const SOURCE_NAMES: Record<string, string> = {
  bea_calendar: "美国经济分析局日历", bls_calendar: "美国劳工统计局日历", eia_energy: "美国能源信息署",
  llm_web_search: "网页检索", fed_rss: "美联储公告", fomc_calendar: "美联储议息日历", fred_calendar: "FRED 日历",
  gdelt_news: "GDELT 新闻", google_news_rss: "Google 新闻", reuters_public_news: "路透社公开报道",
};

export function GoldFlashSources({ edition }: { edition: GoldFlashEdition }) {
  const unavailable = edition.sources.filter(source => !["success", "ok", "available"].includes(source.status));
  return edition.run_id ? <ResearchDetails label={unavailable.length ? `本批 ${unavailable.length} 个来源未完整取得` : "查看本批来源与整理方式"}>
    <p className="event-flow-body">整理方式 · {edition.editor_status === "disabled" || edition.editor_status === "unavailable" ? "按中文来源规则解读" : edition.editor_model ? `${edition.editor_model} 筛选并整理成中文` : "筛选并整理成中文"}</p>
    {unavailable.map(source =>
      <p key={source.name} className="event-flow-muted">{SOURCE_NAMES[source.name] ?? source.name} · {source.status === "partial" || source.status === "partial_success" ? "部分可用" : "本批未完整取得"}</p>)}
  </ResearchDetails> : null;
}
