import type {
  EventFlowBriefSummary,
  EventFlowReportInputItem,
  EventFlowTableRow,
  EventFlowTimelineItem,
  EventFlowRelatedNewsItem,
  EventImpactSummary,
  EventFlowViewModel,
  EventFlowEdition,
  EventImportance,
  EventStatus,
  EventImpact,
  EventType,
  PricingStatus,
  EventFlowActionResponse,
  EventFlowImpactReadModel,
  EventFlowMarketReactionReadModel,
  EventFlowProgressTrigger,
  EventFlowProgressTriggerBundle,
  Jin10ArticleBrief,
  Jin10ArticleBriefBundle,
} from "@/types/event-flow";
import type { SourceRef } from "@/types/common";
import type {
  GoldMacroOverview,
  GoldMainline,
  GoldMainlineEventLink,
  GoldMainlinesViewModel,
  GoldNetBias,
  TransmissionPath,
} from "@/types/gold-mainlines";
import { formatAssetToken, translateEventFlowValue } from "@/components/event-flow/eventFlowFormat";
import { fetchJson } from "@/adapters/apiClient";
import { fetchEventEditionJson } from "./eventFlowEdition";
import {
  formatGoldDriverLabel,
  formatGoldMainlineLabel,
  formatGoldNetBiasLabel,
  formatTransmissionPathLabel,
  normalizeGoldMainlineId,
} from "@/components/shared/goldMainlineFormat";

export async function fetchEventFlowOverviewView(init?: RequestInit, view: "compact" | "summary" = "compact"): Promise<EventFlowViewModel> {
  const rawOverview = await fetchJson<Record<string, unknown>>(`/api/events/flow/overview?view=${view}`, init);
  return _mapApiToViewModel(rawOverview);
}

export async function fetchEventFlowEventImpact(
  eventId: string,
  init?: RequestInit,
  edition?: EventFlowEdition,
): Promise<EventFlowImpactReadModel> {
  return fetchEventEditionJson<EventFlowImpactReadModel>(`/api/events/${encodeURIComponent(eventId)}/impact`, init, edition);
}

export async function fetchEventFlowMarketReaction(
  eventId: string,
  init?: RequestInit,
  edition?: EventFlowEdition,
): Promise<EventFlowMarketReactionReadModel> {
  return fetchEventEditionJson<EventFlowMarketReactionReadModel>(`/api/events/${encodeURIComponent(eventId)}/market-reaction`, init, edition);
}

export async function fetchEventFlowReportInputsView(current: EventFlowViewModel, signal?: AbortSignal, edition?: EventFlowEdition): Promise<EventFlowViewModel> {
  try {
    const reportInputs = await fetchEventEditionJson<Record<string, unknown>>("/api/events/report-inputs", { signal }, edition ?? current.edition ?? undefined);
    return _mergeReportInputsIntoViewModel(current, reportInputs);
  } catch (error) {
    if (signal?.aborted) throw error;
    // Report inputs are supplementary; keep the event-flow shell usable.
  }
  return current;
}

export async function fetchEventFlowView(signal?: AbortSignal, edition?: EventFlowEdition): Promise<EventFlowViewModel> {
  const rawOverview = await fetchEventEditionJson<Record<string, unknown>>(
    "/api/events/flow/overview?view=compact&include_report_inputs=true",
    { signal }, edition,
  );
  const overview = _mapApiToViewModel(rawOverview);
  const embedded = rawOverview.report_inputs;
  if (embedded && typeof embedded === "object" && !Array.isArray(embedded)) {
    return _mergeReportInputsIntoViewModel(overview, embedded as Record<string, unknown>, asRecord(rawOverview.headline_translations));
  }
  return fetchEventFlowReportInputsView(overview, signal, edition);
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asOptionalCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function asSourceRefs(value: unknown): SourceRef[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is SourceRef => Boolean(item) && typeof item === "object")
    .map(normalizeSourceRef);
}

function asStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0) : [];
}

function asGoldMainlineList(value: unknown): GoldMainline[] {
  return asStringList(value)
    .map((item) => normalizeGoldMainlineId(item))
    .filter((item): item is GoldMainline => Boolean(item));
}

function goldLinkMainlineIds(link: GoldMainlineEventLink | undefined): GoldMainline[] {
  if (!link) return [];
  return [
    ...asGoldMainlineList(link.mainline_ids),
    ...asGoldMainlineList([link.primary_mainline]),
  ].filter((item, index, items) => items.indexOf(item) === index);
}

function asTransmissionPathList(value: unknown): TransmissionPath[] {
  return asStringList(value) as TransmissionPath[];
}

const GOLD_NET_BIAS_VALUES = new Set<string>([
  "strong_bullish",
  "bullish",
  "neutral_bullish",
  "neutral",
  "neutral_bearish",
  "bearish",
  "strong_bearish",
  "mixed",
  "unknown",
]);

function asGoldNetBias(value: unknown): GoldNetBias | null {
  const text = asString(value);
  if (!text) return null;
  if (text === "uncertain") return "unknown";
  return GOLD_NET_BIAS_VALUES.has(text) ? text as GoldNetBias : null;
}

function asGoldMainline(value: unknown): GoldMainline | null {
  const text = asString(value);
  return normalizeGoldMainlineId(text);
}

function normalizeGoldMacroOverview(value: unknown): GoldMacroOverview | null {
  const record = asRecord(value);
  return Object.keys(record).length > 0 ? record as unknown as GoldMacroOverview : null;
}

function normalizeGoldMainlinesViewModel(value: unknown): GoldMainlinesViewModel | null {
  const record = asRecord(value);
  return Object.keys(record).length > 0 ? record as unknown as GoldMainlinesViewModel : null;
}

function goldEventLinksById(value: GoldMainlinesViewModel | null): Map<string, GoldMainlineEventLink> {
  const links = Array.isArray(value?.event_links) ? value.event_links : [];
  return new Map(
    links
      .filter((link) => typeof link.event_id === "string" && link.event_id.trim().length > 0)
      .map((link) => [link.event_id, link]),
  );
}

function goldNetEffectFromLink(link: GoldMainlineEventLink | undefined): GoldNetBias | null {
  const directionByAsset = asRecord(link?.direction_by_asset);
  return asGoldNetBias(directionByAsset.XAUUSD)
    ?? asGoldNetBias(directionByAsset.gold)
    ?? asGoldNetBias(directionByAsset.GC)
    ?? null;
}

export function normalizeEventPricing(value: unknown): PricingStatus {
  const normalized = asString(value).trim().toLowerCase();
  if (normalized === "priced" || normalized === "confirmed" || normalized === "已定价") return "已定价";
  if (normalized === "partial" || normalized === "partially_priced" || normalized === "部分定价") return "部分定价";
  if (normalized === "unpriced" || normalized === "未定价") return "未定价";
  return "未核验";
}

function normalizeEventImpact(value: unknown): EventImpact {
  const raw = asString(value);
  if (!raw) return "未评估";
  if (/[一-鿿]/.test(raw)) {
    return raw as EventImpact;
  }

  const normalized = raw.toLowerCase().replace(/[\s-]+/g, "_");
  if (["bullish", "strong_bullish", "neutral_bullish", "positive"].includes(normalized)) return "利多黄金";
  if (["bearish", "strong_bearish", "neutral_bearish", "negative"].includes(normalized)) return "利空黄金";
  if (["mixed", "neutral", "two_sided", "uncertain"].includes(normalized)) return "混合";
  if (normalized === "high_volatility") return "高波动待定";
  return "未评估";
}

function goldBiasToEventImpact(value: GoldNetBias | null): EventImpact {
  if (value === "strong_bullish" || value === "bullish" || value === "neutral_bullish") return "利多黄金";
  if (value === "strong_bearish" || value === "bearish" || value === "neutral_bearish") return "利空黄金";
  if (value === "mixed") return "混合";
  return "双向波动";
}

function goldMainlineToEventType(value: GoldMainline | null | undefined): EventType {
  if (value === "fed_policy_path" || value === "real_rates_usd") return "宏观数据";
  if (value === "oil_prices" || value === "geopolitical_war_risk") return "地缘/能源";
  if (value === "etf_flows" || value === "institutional_sentiment") return "资金流";
  if (value === "gold_technical_levels") return "市场价格";
  return "市场事件";
}

function goldLinkSummary(link: GoldMainlineEventLink): string {
  const paths = (link.transmission_path_ids ?? []).map(formatTransmissionPathLabel);
  const drivers = [
    ...(link.bullish_drivers ?? []),
    ...(link.bearish_drivers ?? []),
    link.dominant_driver ?? "",
  ].filter(Boolean).map(formatGoldDriverLabel);
  const checks = (link.verification_needed ?? []).map(formatGoldDriverLabel);
  const parts = [
    paths.length ? `传导链：${paths.join(" / ")}` : "",
    drivers.length ? `驱动：${drivers.join(" / ")}` : "",
    checks.length ? `待验证：${checks.join(" / ")}` : "",
  ].filter(Boolean);
  return parts.join("；") || "黄金主线引擎返回事件归因，但尚未返回驱动拆解。";
}

function timelineFromGoldLinks(
  goldMainlines: GoldMainlinesViewModel | null,
  goldMacroOverview: GoldMacroOverview | null,
  fallbackUpdatedAt: string,
): EventFlowTimelineItem[] {
  const links = Array.isArray(goldMainlines?.event_links) ? goldMainlines.event_links : [];
  const asOf = goldMainlines?.as_of || goldMacroOverview?.as_of || fallbackUpdatedAt;
  const date = asOf?.slice(0, 10) || "";
  const time = asOf?.slice(11, 16) || "";

  return links.map((link, index) => {
    const mainlineIds = goldLinkMainlineIds(link);
    const primaryMainline = asGoldMainline(link.primary_mainline) ?? mainlineIds[0] ?? null;
    const netEffect = goldNetEffectFromLink(link);
    const title = `${formatGoldMainlineLabel(primaryMainline)}归因：${formatGoldNetBiasLabel(netEffect ?? "unknown")}`;
    const assets = Object.keys(asRecord(link.direction_by_asset)).join(" / ") || goldMainlines?.asset || "XAUUSD";

    return {
      id: link.event_id || `gold-mainline-link-${index}`,
      time,
      date,
      title,
      desc: goldLinkSummary(link),
      type: goldMainlineToEventType(primaryMainline),
      importance: link.changed_dominant_theme ? "高" : "中",
      status: "发展中",
      impact: goldBiasToEventImpact(netEffect),
      source: "黄金主线引擎",
      assets,
      period: "主线归因",
      pricing: normalizeEventPricing(link.pricing_status),
      verification_status: link.verification_status ?? null,
      risk_level: link.changed_dominant_theme ? "high" : "medium",
      event_kind: "gold_mainline_link",
      raw_event_type: "gold_mainline_link",
      source_refs: link.source_refs,
      affected_assets: assets.split("/").map((item) => item.trim()).filter(Boolean),
      impact_path: (link.transmission_path_ids ?? []).map(formatTransmissionPathLabel).join(" / ") || null,
      gold_impact: formatGoldNetBiasLabel(netEffect ?? "unknown"),
      market_validation: {},
      market_snapshot: {},
      related_news_items: [],
      mainlines: mainlineIds,
      primary_mainline: primaryMainline,
      transmission_chains: link.transmission_path_ids ?? [],
      dominant_driver: link.dominant_driver ?? null,
      bullish_drivers: link.bullish_drivers ?? [],
      bearish_drivers: link.bearish_drivers ?? [],
      net_effect: netEffect,
      verification_needed: link.verification_needed ?? [],
      verification_chain: link.verification_chain ?? null,
      changed_dominant_theme: Boolean(link.changed_dominant_theme),
    };
  });
}

export function eventTableRow(event: EventFlowTimelineItem): EventFlowTableRow {
  return {
    id: event.id,
    time: [event.date, event.time].filter(Boolean).join(" ").trim() || event.time,
    title: event.title,
    type: event.type,
    source: event.source ?? "事件流",
    assets: event.assets ?? event.affected_assets?.join(", ") ?? "—",
    impact: event.impact,
    pricing: event.pricing ?? "未核验",
    period: event.period ?? "主线",
    stars: event.importance === "高" ? 5 : event.importance === "中" ? 3 : 1,
    verification_status: event.verification_status,
    risk_level: event.risk_level,
    event_kind: event.event_kind,
    source_refs: event.source_refs,
    related_news_items: event.related_news_items,
    independent_source_count: event.independent_source_count ?? null,
    reference_count: event.reference_count ?? null,
    republication_count: event.republication_count ?? null,
  };
}

const SOURCE_NAME_MAP: Record<string, string> = {
  reuters: "路透",
  reuters_public_news: "路透快讯",
  google_news_rss: "Google 新闻",
  gdelt_news: "GDELT 新闻",
  jin10: "金十",
  jin10_article_briefs: "金十文章摘要",
  federal_reserve: "美联储",
  fed: "美联储",
  bls: "美国劳工统计局",
  world_gold_council: "世界黄金协会",
};

const SOURCE_REF_LABEL_MAP: Record<string, string> = {
  "fed:warsh:2026-05-22": "美联储凯文·沃什宣誓公告",
  "wgc:etf:2026-05": "世界黄金协会黄金交易型基金资金流",
  "reuters:gold:2026-06-11": "路透：黄金反弹",
  "bls:cpi:2026-05": "美国劳工统计局消费者价格指数 2026-05",
  "bls:employment:2026-05": "美国劳工统计局就业数据 2026-05",
  "bls:ppi-calendar:2026-06-11": "美国劳工统计局生产者价格指数日历",
};

const TOPIC_NAME_MAP: Record<string, string> = {
  gold: "黄金",
  silver: "白银",
  inflation: "通胀",
  rates: "利率",
  energy: "能源",
  macro: "宏观",
  geopolitics: "地缘",
  geopolitical: "地缘",
  safe_haven: "避险",
  shipping: "航运",
  fx: "外汇",
  oil: "原油",
};

function hasChinese(value: string | null | undefined): boolean {
  const text = value ?? "";
  return /[\u4e00-\u9fff]/.test(text);
}

function normalizeInlineText(value: string | null | undefined): string {
  return (value ?? "").replace(/\s+/g, " ").trim();
}

function cleanupWireTitle(value: string): string {
  return normalizeInlineText(value)
    .replace(/\s*-\s*Reuters$/i, "")
    .replace(/\s+Reuters$/i, "")
    .replace(/\s*,?\s*data shows$/i, "")
    .trim();
}

function translateSourceName(value: string | null | undefined): string {
  const text = normalizeInlineText(value);
  if (!text) return "来源未知";
  if (hasChinese(text)) return text;
  const key = text.toLowerCase().replace(/[\s/-]+/g, "_");
  if (SOURCE_NAME_MAP[key]) return SOURCE_NAME_MAP[key];
  if (key.includes("reuters")) return "路透";
  if (key.includes("google_news")) return "Google 新闻";
  if (key.includes("gdelt")) return "GDELT 新闻";
  if (key.includes("jin10")) return "金十";
  if (key.includes("federal_reserve") || key.includes("fed")) return "美联储";
  if (key.includes("world_gold_council")) return "世界黄金协会";
  if (key.includes("bls")) return "美国劳工统计局";
  return text;
}

function translateAssetList(values: string[] | null | undefined): string[] {
  return (values ?? []).map(formatAssetToken);
}

function translateTopicToken(token: string): string {
  const text = normalizeInlineText(token);
  if (!text) return "";
  if (hasChinese(text)) return text;
  const key = text.toLowerCase().replace(/[\s/-]+/g, "_");
  return TOPIC_NAME_MAP[key] ?? text;
}

function chineseNameText(value: string): string {
  return value
    .replace(/\bKevin Warsh\b/gi, "凯文·沃什")
    .replace(/\bWarsh\b/gi, "凯文·沃什")
    .replace(/\bFederal Reserve\b/gi, "美联储")
    .replace(/\bReuters\b/gi, "路透")
    .replace(/\bBLS\b/gi, "美国劳工统计局")
    .replace(/\bWorld Gold Council\b/gi, "世界黄金协会")
    .replace(/\bFOMC\b/gi, "联邦公开市场委员会")
    .replace(/\bCPI\b/gi, "消费者价格指数")
    .replace(/\bPPI\b/gi, "生产者价格指数")
    .replace(/\bGDP\b/gi, "国内生产总值")
    .replace(/\bIEA\b/gi, "国际能源署")
    .replace(/\bWTI\b/gi, "纽约原油")
    .replace(/\bBrent\b/gi, "布伦特原油")
    .replace(/\bNagel\b/gi, "纳格尔")
    .replace(/\bETF\b/gi, "交易型基金")
    .replace(/\bXAUUSD\b/gi, "黄金")
    .replace(/\bGC\b/g, "芝商所黄金")
    .replace(/\bDXY\b/gi, "美元指数")
    .replace(/\bUS10Y\b/gi, "10年期美债")
    .replace(/\bUS02Y\b/gi, "2年期美债")
    .replace(/\bUS2Y\b/gi, "2年期美债")
    .replace(/\b2Y\/10Y\b/gi, "2年期与10年期美债");
}

function buildSourceRefLabel(ref: SourceRef): string {
  if (ref.source_ref && SOURCE_REF_LABEL_MAP[ref.source_ref]) return SOURCE_REF_LABEL_MAP[ref.source_ref];
  if (ref.label) return chineseNameText(ref.label);
  if (ref.provider) return translateSourceName(ref.provider);
  if (ref.source_ref?.startsWith("reuters:")) return "路透来源";
  if (ref.source_ref?.startsWith("fed:")) return "美联储来源";
  if (ref.source_ref?.startsWith("bls:")) return "美国劳工统计局来源";
  if (ref.source_ref?.startsWith("wgc:")) return "世界黄金协会来源";
  return chineseNameText(ref.source_ref ?? "来源");
}

function normalizeSourceRef(ref: SourceRef): SourceRef {
  return {
    ...ref,
    provider: ref.provider ? translateSourceName(ref.provider) : ref.provider,
    label: buildSourceRefLabel(ref),
  };
}

// Match an entire original headline before formatting it. Risk points may carry
// two separate codes from the brief. Neither belongs to the translated claim.
function readerHeadline(source: string, labels: Record<string, unknown>) {
  const direct = asString(labels[source]);
  if (direct) return direct;
  const parts = source.split(" | ");
  if (parts.length < 3) return source;
  const codes = parts.splice(-2);
  const title = asString(labels[parts.join(" | ")]);
  return title ? [title, ...codes.map(code => translateEventFlowValue(code))].join(" · ") : source;
}

function normalizeRelatedNewsItems(value: unknown, labels: Record<string, unknown>): EventFlowRelatedNewsItem[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    .flatMap((item, index) => {
      const source = asString(item.source, "unknown");
      const title = asString(item.title, "");
      const sourceType = asString(item.source_type) || null;
      const display = readerHeadline(title, labels);
      const headline = title ? buildChineseHeadline(display) : "";
      if (!headline) return [];
      const summary = toChineseContent(asString(item.summary));
      return {
        news_item_id: asString(item.news_item_id) || asString(item.source_ref) || `${source}-${index}`,
        source_ref: asString(item.source_ref) || null,
        source,
        source_label: translateSourceName(asString(item.source_label) || source),
        source_type: sourceType,
        title: headline,
        ...(display !== title && { original_title: title }),
        summary: summary || null,
        importance: asString(item.importance) || null,
        confidence: item.confidence == null ? null : asNumber(item.confidence),
        url: asString(item.url) || null,
        publisher: asString(item.publisher) || null,
        publisher_url: asString(item.publisher_url) || null,
        original_url: asString(item.original_url) || null,
        source_event_id: asString(item.source_event_id) || null,
        domain: asString(item.domain) || null,
        published_at: asString(item.published_at) || null,
        raw_path: asString(item.raw_path) || null,
        parsed_path: asString(item.parsed_path) || null,
        status: asString(item.status) || null,
        evaluation_role: asString(item.evaluation_role) || null,
      };
    });
}

function buildChineseHeadline(value: string): string {
  const text = cleanupWireTitle(value);
  if (!text) return "事件标题缺失";
  // A wire headline is a fact. Keep foreign-language source text intact;
  // translating a known phrase here must not turn it into a new market claim.
  if (!hasChinese(text)) return text;
  return chineseNameText(text);
}

function toChineseContent(
  value: string | null | undefined,
  fallback = "",
): string {
  const text = normalizeInlineText(value);
  if (!text) return fallback;
  if (!hasChinese(text)) return text;
  return chineseNameText(text);
}

function normalizeBrief(brief: Record<string, unknown>): Jin10ArticleBrief {
  const articleClass = asString(brief.article_class);
  const headline = buildChineseHeadline(asString(brief.headline));
  const analysisSummary = toChineseContent(asString(brief.analysis_summary));
  const originalExcerpt = toChineseContent(asString(brief.original_excerpt));

  return {
    brief_id: asString(brief.brief_id),
    article_class: articleClass,
    display_bucket: asString(brief.display_bucket),
    headline,
    source_url: asString(brief.source_url),
    final_url: asString(brief.final_url) || null,
    access_status: asString(brief.access_status),
    original_excerpt: originalExcerpt,
    key_points: Array.isArray(brief.key_points)
      ? brief.key_points.map((item) => toChineseContent(typeof item === "string" ? item : "")).filter(Boolean)
      : [],
    analysis_summary: analysisSummary,
    asset_tags: translateAssetList(Array.isArray(brief.asset_tags) ? brief.asset_tags.filter((item): item is string => typeof item === "string") : []),
    topic_tags: Array.isArray(brief.topic_tags)
      ? brief.topic_tags.filter((item): item is string => typeof item === "string").map(translateTopicToken)
      : [],
    suggested_actions: Array.isArray(brief.suggested_actions) ? brief.suggested_actions.filter((item): item is string => typeof item === "string") : [],
    source_refs: Array.isArray(brief.source_refs) ? brief.source_refs as Array<Record<string, unknown>> : [],
    detail_artifacts: asRecord(brief.detail_artifacts),
    data_quality: asRecord(brief.data_quality),
    created_at: asString(brief.created_at) || null,
  };
}

function normalizeEventImpactSummary(value: unknown): EventImpactSummary | null {
  const raw = asRecord(value);
  if (Object.keys(raw).length === 0) return null;
  const events = Array.isArray(raw.events) ? raw.events.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item)) : [];
  return {
    bias: asString(raw.bias, "unknown"),
    confidence: typeof raw.confidence === "number" && Number.isFinite(raw.confidence) ? raw.confidence : null,
    summary: asString(raw.summary),
    sentiment: asRecord(raw.sentiment),
    riskRadar: asRecord(raw.risk_radar),
    events,
    llmModel: typeof raw.llm_model === "string" ? raw.llm_model : null,
    llmElapsedSeconds: typeof raw.llm_elapsed_seconds === "number" ? raw.llm_elapsed_seconds : null,
  };
}

function normalizeBriefList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      if (typeof item === "string") return item;
      const raw = asRecord(item);
      return (
        asString(raw.what_happened) ||
        asString(raw.event_name) ||
        asString(raw.title) ||
        asString(raw.summary) ||
        asString(raw.event_type)
      );
    })
    .filter((item) => item.length > 0)
    .slice(0, 5);
}

function normalizeBriefSummary(value: unknown, labels: Record<string, unknown>): EventFlowBriefSummary | null {
  const raw = asRecord(value);
  if (Object.keys(raw).length === 0) return null;

  const marketMainline = asRecord(raw.market_mainline);
  const counts = asRecord(raw.counts);
  const reportInputs = asRecord(raw.report_inputs);
  const artifactRef = asRecord(raw.artifact_ref);

  const display = (text: string) => toChineseContent(readerHeadline(text, labels));
  const headline = buildChineseHeadline(readerHeadline(asString(marketMainline.headline) || asString(marketMainline.summary), labels));
  const summary = display(asString(marketMainline.summary));

  return {
    headline: headline || "事件主线待确认",
    summary: summary || "暂无可用事件摘要。",
    status: asString(marketMainline.status) || null,
    riskLevel: asString(marketMainline.risk_level) || null,
    verificationStatus: asString(marketMainline.verification_status) || null,
    pricingStatus: asString(marketMainline.pricing_status) ? normalizeEventPricing(marketMainline.pricing_status) : null,
    artifactPath: asString(artifactRef.path) || null,
    counts: {
      confirmedEventCount: asNumber(counts.confirmed_event_count),
      candidateEventCount: asNumber(counts.candidate_event_count),
      unconfirmedRiskCount: asNumber(counts.unconfirmed_risk_count),
      calendarEventCount: asNumber(counts.calendar_event_count),
      sourceRefCount: asNumber(counts.source_ref_count),
    },
    newsHighlights: normalizeBriefList(reportInputs.news_highlights).map(display),
    watchlist: normalizeBriefList(reportInputs.watchlist).map(display),
    riskPoints: normalizeBriefList(reportInputs.risk_points).map(display),
  };
}

function normalizeArticleBriefBundle(value: unknown): Jin10ArticleBriefBundle | null {
  const raw = asRecord(value);
  if (Object.keys(raw).length === 0) return null;
  const briefs = Array.isArray(raw.briefs)
    ? raw.briefs
        .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
        .map((item) => normalizeBrief(item))
    : [];
  return {
    status: (asString(raw.status, "empty") as Jin10ArticleBriefBundle["status"]),
    date: asString(raw.date),
    run_id: asString(raw.run_id),
    artifact_path: asString(raw.artifact_path),
    as_of: asString(raw.as_of) || null,
    rule_version: asString(raw.rule_version) || null,
    brief_count: asNumber(raw.brief_count, briefs.length),
    display_bucket_counts: asRecord(raw.display_bucket_counts) as Record<string, number>,
    article_class_counts: asRecord(raw.article_class_counts) as Record<string, number>,
    access_status_counts: asRecord(raw.access_status_counts) as Record<string, number>,
    briefs,
    data_quality: asRecord(raw.data_quality),
  };
}

function sourceDomainFromRefs(refs: SourceRef[]): string | null {
  for (const ref of refs) {
    const domain = asString((ref as unknown as Record<string, unknown>).domain);
    if (domain) return domain;
  }
  return null;
}

function publishedAtFromRefs(refs: SourceRef[]): string | null {
  for (const ref of refs) {
    const publishedAt = asString((ref as unknown as Record<string, unknown>).published_at);
    if (publishedAt) return publishedAt;
  }
  return null;
}

function normalizeProgressTrigger(value: Record<string, unknown>): EventFlowProgressTrigger {
  const refs = asSourceRefs(value.source_refs);
  const sourceTitle = asString(value.source_title) || asString(value.evidence_text) || "重点事件进展";
  return {
    trigger_id: asString(value.trigger_id) || asString(value.source_event_id) || sourceTitle,
    trigger_type: asString(value.trigger_type),
    event_type: asString(value.event_type),
    priority: asString(value.priority),
    status: asString(value.status),
    source_title: toChineseContent(sourceTitle, buildChineseHeadline(sourceTitle)),
    evidence_text: toChineseContent(asString(value.evidence_text)),
    source_url: asString(value.source_url),
    created_at: asString(value.created_at) || null,
    published_at: publishedAtFromRefs(refs),
    source_domain: sourceDomainFromRefs(refs),
    asset_tags: translateAssetList(Array.isArray(value.asset_tags) ? value.asset_tags.filter((item): item is string => typeof item === "string") : []),
    topic_tags: Array.isArray(value.topic_tags)
      ? value.topic_tags.filter((item): item is string => typeof item === "string").map(translateTopicToken)
      : [],
    source_refs: refs,
    data_quality: asRecord(value.data_quality),
  };
}

function normalizeProgressTriggerBundle(value: unknown): EventFlowProgressTriggerBundle | null {
  const raw = asRecord(value);
  if (Object.keys(raw).length === 0) return null;
  const triggers = Array.isArray(raw.triggers)
    ? raw.triggers
        .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
        .map((item) => normalizeProgressTrigger(item))
    : [];
  return {
    status: (asString(raw.status, "empty") as EventFlowProgressTriggerBundle["status"]),
    date: asString(raw.date),
    run_id: asString(raw.run_id),
    artifact_path: asString(raw.artifact_path),
    as_of: asString(raw.as_of) || null,
    rule_version: asString(raw.rule_version) || null,
    trigger_count: asNumber(raw.trigger_count, triggers.length),
    triggers,
    data_quality: asRecord(raw.data_quality),
  };
}

function normalizeReportInputItems(value: unknown, labels: Record<string, unknown>): EventFlowReportInputItem[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      const raw = asRecord(item);
      const inputId = asString(raw.input_id);
      const title = asString(raw.title);
      if (!inputId || !title) return null;
      const display = readerHeadline(title, labels);
      const normalized: EventFlowReportInputItem = {
        input_id: inputId,
        input_kind: asString(raw.input_kind, "summary"),
        group: asString(raw.group, "未分类"),
        title: buildChineseHeadline(display),
        ...(display !== title && { original_title: title }),
        summary: toChineseContent(readerHeadline(asString(raw.summary), labels)),
        verification_status: asString(raw.verification_status) || null,
        access_status: asString(raw.access_status) || null,
        artifact_path: asString(raw.artifact_path) || null,
        source_url: asString(raw.source_url) || null,
        source_refs: asSourceRefs(raw.source_refs),
        task_status: asString(raw.task_status) || null,
      };
      return normalized;
    })
    .filter(Boolean) as EventFlowReportInputItem[];
}

function _mapApiToViewModel(raw: Record<string, unknown>): EventFlowViewModel {
  const events = (raw.events as Array<Record<string, unknown>>) ?? [];
  const labels = asRecord(raw.headline_translations);
  const briefSummary = normalizeBriefSummary(raw.brief_summary, labels);
  const goldMacroOverview = normalizeGoldMacroOverview(raw.gold_macro_overview);
  const goldMainlines = normalizeGoldMainlinesViewModel(raw.gold_mainlines);
  const goldLinksByEventId = goldEventLinksById(goldMainlines);
  const eventTimeline = events.map((e, index): EventFlowTimelineItem => {
    const original = asString(e.title);
    const display = readerHeadline(original, labels);
    const title = buildChineseHeadline(display);
    const assets = asStringList(e.affected_assets);
    const eventId = asString(e.id, String(index));
    const goldLink = goldLinksByEventId.get(eventId);
    const mainlineIds = goldLinkMainlineIds(goldLink);
    const verification = asString(e.verification_status) || goldLink?.verification_status || null;
    const status: EventStatus = e.kind === "calendar" ? "即将公布"
      : verification === "unverified" || verification === "single_source" ? "待核实"
      : verification === "official_confirmed" ? "已公布" : "发展中";
    return {
      id: eventId,
      time: (e.time as string) ?? "",
      date: "",
      title,
      ...(display !== original && { original_title: original }),
      desc: toChineseContent(
        asString(e.summary) || asString(e.description) || asString(e.desc) || asString(e.original_excerpt),
      ),
      type: "市场事件",
      importance: ((e.importance as string) ?? "低") as EventImportance,
      status,
      impact: normalizeEventImpact(e.impact),
      source: translateSourceName(asString(e.source) || null),
      assets: translateAssetList(assets).join(" / "),
      period: "",
      pricing: normalizeEventPricing(e.pricing),
      verification_status: verification,
      risk_level: asString(e.risk_level) || null,
      event_kind: asString(e.kind) || null,
      raw_event_type: asString(e.event_type) || null,
      source_refs: asSourceRefs(e.source_refs),
      affected_assets: assets,
      impact_path: asString(e.impact_path) || null,
      gold_impact: asString(e.gold_impact) || null,
      silver_impact: asString(e.silver_impact) || null,
      dollar_impact: asString(e.dollar_impact) || null,
      yield_impact: asString(e.yield_impact) || null,
      oil_impact: asString(e.oil_impact) || null,
      market_validation: asRecord(e.market_validation),
      market_snapshot: asRecord(e.market_snapshot),
      independent_source_count: asOptionalCount(e.independent_source_count),
      reference_count: asOptionalCount(e.reference_count),
      republication_count: asOptionalCount(e.republication_count),
      related_news_items: normalizeRelatedNewsItems(e.related_news_items, labels),
      mainlines: mainlineIds.length ? mainlineIds : asGoldMainlineList(e.mainline_ids),
      primary_mainline: asGoldMainline(goldLink?.primary_mainline) ?? asGoldMainline(e.primary_mainline),
      transmission_chains: goldLink?.transmission_path_ids ?? asTransmissionPathList(e.transmission_path_ids),
      dominant_driver: goldLink?.dominant_driver ?? (asString(e.dominant_driver) || null),
      bullish_drivers: goldLink?.bullish_drivers ?? asStringList(e.bullish_drivers),
      bearish_drivers: goldLink?.bearish_drivers ?? asStringList(e.bearish_drivers),
      net_effect: goldNetEffectFromLink(goldLink) ?? asGoldNetBias(e.net_effect),
      verification_needed: goldLink?.verification_needed ?? asStringList(e.verification_needed),
      verification_chain: goldLink?.verification_chain ?? asRecord(e.verification_chain),
      changed_dominant_theme: Boolean(goldLink?.changed_dominant_theme ?? e.changed_dominant_theme),
    };
  });

  const timeline: EventFlowTimelineItem[] = eventTimeline.length > 0
    ? eventTimeline
    : timelineFromGoldLinks(goldMainlines, goldMacroOverview, asString(raw.updated_at));

  return {
    status: (raw.status as EventFlowViewModel["status"]) ?? "partial",
    source: (raw.source as string) ?? "api",
    // The UI refresh timestamp is not a source timestamp. Keep it empty when
    // the read model omits updated_at instead of inventing "now".
    updated_at: asString(raw.updated_at),
    edition: raw.date && raw.run_id ? {
      date: asString(raw.date), run_id: asString(raw.run_id), as_of: asString(raw.as_of) || undefined,
    } : null,
    timeline,
    chain: [],
    sentiment: [],
    radar: [],
    table: timeline.map(eventTableRow),
    reports: [],
    event_impact_summary: normalizeEventImpactSummary(raw.event_impact_summary),
    brief_summary: briefSummary,
    daily_analysis_triggers: normalizeProgressTriggerBundle(raw.daily_analysis_triggers),
    article_briefs: normalizeArticleBriefBundle(raw.article_briefs),
    report_input_items: [],
    gold_macro_overview: goldMacroOverview,
    gold_mainlines: goldMainlines,
    has_data: events.length > 0 || timeline.length > 0 || briefSummary !== null,
    source_refs: asSourceRefs(raw.source_refs),
  };
}

function _mergeReportInputsIntoViewModel(
  overview: EventFlowViewModel, raw: Record<string, unknown>, labels = asRecord(raw.headline_translations),
): EventFlowViewModel {
  const refs = asSourceRefs(raw.source_refs);
  return {
    ...overview,
    brief_summary: normalizeBriefSummary(raw.brief_summary, labels) ?? overview.brief_summary ?? null,
    daily_analysis_triggers: normalizeProgressTriggerBundle(raw.daily_analysis_triggers) ?? overview.daily_analysis_triggers ?? null,
    article_briefs: normalizeArticleBriefBundle(raw.article_briefs) ?? overview.article_briefs ?? null,
    report_input_items: normalizeReportInputItems(raw.actionable_inputs, labels),
    source_refs: refs.length > 0 ? refs : overview.source_refs,
  };
}

// ── Event Flow Actions (write operations) ──────────────────────

export async function linkEventFlowBrief(
  briefId: string,
  body: { target_event_id: string; report_id?: string },
): Promise<EventFlowActionResponse> {
  return fetchJson<EventFlowActionResponse>(`/api/events/briefs/${briefId}/link`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function ignoreEventFlowBrief(
  briefId: string,
  body: { reason?: string },
): Promise<EventFlowActionResponse> {
  return fetchJson<EventFlowActionResponse>(`/api/events/briefs/${briefId}/ignore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function reviewEventFlowEvent(
  eventId: string,
  body: { reason?: string; review?: string },
): Promise<EventFlowActionResponse> {
  return fetchJson<EventFlowActionResponse>(`/api/events/${eventId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      reason: body.reason ?? body.review,
    }),
  });
}

export async function includeEventFlowReportInput(
  inputId: string,
  body: { reason?: string },
): Promise<EventFlowActionResponse> {
  return fetchJson<EventFlowActionResponse>(`/api/events/report-inputs/${inputId}/include`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function excludeEventFlowReportInput(
  inputId: string,
  body: { reason?: string },
): Promise<EventFlowActionResponse> {
  return fetchJson<EventFlowActionResponse>(`/api/events/report-inputs/${inputId}/exclude`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
