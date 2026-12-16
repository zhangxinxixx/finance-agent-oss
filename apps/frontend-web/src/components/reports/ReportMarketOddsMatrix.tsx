import { readableWarning } from "@/lib/researchReading";
import { useState } from "react";
import { CheckCircle2, ExternalLink, FileSearch, Layers3, Search, SearchCheck, Sparkles } from "lucide-react";
import { Link } from "react-router-dom";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { MarketOddsEvidenceDrawer } from "@/components/reports/MarketOddsEvidenceDrawer";
import type { MarketOddsEvidenceItemView, MarketOddsEvidenceViewModel, ReportDetailView } from "@/types/reports";
import {
  acceptedAnalysisReady,
  formatOddsDeltaPp,
  formatUsdCompact,
  oddsAssetLabel,
  oddsDataDate,
  oddsFreshnessLabel,
  oddsSnapshotDate,
  qualifiedOddsComparisons,
  qualifiedOddsItems,
} from "@/components/market-monitor/marketOddsQuality";

function oddsThemeTone(groupKey: string, asset?: string): "gold" | "blue" | "rose" | "purple" | "emerald" {
  const key = `${groupKey} ${asset ?? ""}`.toUpperCase();
  if (/POLICY|FED|RATE|TREASURY|US10Y|US02Y|SOFR/.test(key)) return "blue";
  if (/OIL|BRENT|WTI|ENERGY|CRUDE/.test(key)) return "rose";
  if (/XAU|XAG|GOLD|SILVER|PRECIOUS/.test(key)) return "gold";
  if (/GEO|WAR|TARIFF|MACRO|CPI|GDP|RECESSION|INFLATION/.test(key)) return "purple";
  if (/FLOW|FX|DXY|USD/.test(key)) return "emerald";
  return "gold";
}

export function ReportMarketOddsMatrix({ data }: { data: ReportDetailView }) {
  const evidence = data.market_odds_evidence;
  if (!evidence) return null;
  return <MarketOddsMatrix evidence={evidence} />;
}

export function MarketOddsMatrix({
  evidence,
  reportDetailPath,
  now = Date.now(),
}: {
  evidence: MarketOddsEvidenceViewModel;
  reportDetailPath?: string | null;
  now?: number;
}) {
  const [selected, setSelected] = useState<MarketOddsEvidenceItemView | null>(null);
  const [activeGroupKey, setActiveGroupKey] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "qualified" | "review">("all");
  const [searchQuery, setSearchQuery] = useState("");

  const allItems = evidence.groups.flatMap((group) => group.items);
  const itemCount = allItems.length;
  const reviewCount = allItems.filter((item) => item.extraction_status === "needs_review").length;
  const qualifiedItems = qualifiedOddsItems(evidence);
  const qualifiedItemSet = new Set(qualifiedItems);
  const isAccepted = itemCount > 0 && qualifiedItems.length === itemCount;
  const dataDate = oddsDataDate(evidence) || "日期未提供";
  const snapshot = oddsSnapshotDate(evidence, now);
  const dataDateLabel = snapshot.status === "recent" ? dataDate
    : snapshot.status === "stale" ? `${dataDate}（历史快照）` : `${dataDate}（日期未核验）`;
  const rawComparisons = evidence.internal_comparisons ?? [];
  const comparisons = qualifiedOddsComparisons(evidence, now);
  const acceptedAnalysis = acceptedAnalysisReady(evidence, now);
  const analysisContext = acceptedAnalysis ? evidence.analysis_context : null;
  const domainCards = acceptedAnalysis ? (evidence.domain_cards ?? []) : [];

  const normalizedQuery = searchQuery.trim().toLowerCase();
  const visibleGroups = evidence.groups
    .filter((group) => activeGroupKey === "all" || group.group_key === activeGroupKey)
    .map((group) => {
      const filteredItems = group.items.filter((item) => {
        const itemQualified = qualifiedItemSet.has(item);
        if (statusFilter === "qualified" && !itemQualified) return false;
        if (statusFilter === "review" && itemQualified) return false;
        if (!normalizedQuery) return true;
        const assetZh = oddsAssetLabel(item.asset) ?? "";
        return (
          item.outcome_label.toLowerCase().includes(normalizedQuery) ||
          item.asset.toLowerCase().includes(normalizedQuery) ||
          assetZh.toLowerCase().includes(normalizedQuery) ||
          (item.ocr_text ?? "").toLowerCase().includes(normalizedQuery)
        );
      });
      return { ...group, items: filteredItems };
    })
    .filter((group) => group.items.length > 0);

  const showFilterBar = evidence.groups.length > 1 || itemCount > 6;

  return (
    <section className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg-card)]">
      <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border-faint)] px-3 py-2.5">
        <div className="mr-1 flex items-center gap-2">
          <Layers3 size={14} className="text-[var(--brand-hover)]" />
          <h2 className="fa-card-title">赔率事件矩阵</h2>
        </div>
        <FAStatusPill tone="warn" dot={false}>外部辅助证据</FAStatusPill>
        <FAStatusPill tone={isAccepted ? "up" : "warn"} dot={false}>
          {isAccepted ? "识别通过" : reviewCount > 0 ? `${reviewCount} 项待复核` : "证据待复核"}
        </FAStatusPill>
        <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-4)]">
          {itemCount} 项 · {evidence.panel_count} 面板
        </span>
        {reportDetailPath ? (
          <Link
            to={reportDetailPath}
            className="ml-auto inline-flex h-7 items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--border)] px-2.5 text-[length:var(--type-caption)] font-semibold text-[var(--brand-hover)] hover:bg-[var(--bg-hover)]"
          >
            查看原始报告
            <ExternalLink size={11} />
          </Link>
        ) : null}
      </div>
      <div className="grid grid-cols-2 gap-px border-b border-[var(--border-faint)] bg-[var(--border-faint)] md:grid-cols-4">
        {[
          ["数据日期", dataDateLabel],
          ["事件分组", `${evidence.groups.length} 组`],
          ["赔率条目", `${itemCount} 项`],
          ["复核状态", isAccepted ? "全部通过" : reviewCount > 0 ? `${reviewCount} 项待复核` : "待核验"],
        ].map(([label, value]) => (
          <div key={label} className="bg-[var(--bg-card-inner)] px-3 py-2">
            <div className="fa-compact-label text-[var(--fg-5)]">{label}</div>
            <div className="mt-0.5 fa-num text-[length:var(--type-subtitle)] font-semibold text-[var(--fg-1)]">{value}</div>
          </div>
        ))}
      </div>
      <p className="border-b border-[var(--border-faint)] px-3 py-2 fa-muted-text">
        {String(evidence.interpretation.notice ?? "外部赔率不独立决定策略方向。")} 点击任意条目可打开原图坐标、OCR 原文及概率口径抽屉。
      </p>
      {analysisContext ? (
        <div className="border-b border-[var(--border-faint)]">
          <div className="grid xl:grid-cols-2">
            <section className="border-b border-[var(--border-faint)] px-3 py-3 xl:border-b-0 xl:border-r">
              <div className="flex items-center gap-2">
                <SearchCheck size={14} className="text-[var(--brand-hover)]" />
                <h3 className="fa-card-title">赔率结构解读</h3>
                <FAStatusPill tone={acceptedAnalysis ? "up" : "warn"} dot={false}>
                  {acceptedAnalysis ? "分析已验收" : "仅原始读数"}
                </FAStatusPill>
              </div>
              <p className="mt-2 fa-body-text">{readableWarning(analysisContext.structure_summary)}</p>
            </section>
            <section className="px-3 py-3">
              <div className="flex items-center gap-2">
                <Sparkles size={14} className="text-[var(--warn)]" />
                <h3 className="fa-card-title">对黄金的辅助含义</h3>
              </div>
              <p className="mt-2 fa-body-text">{readableWarning(analysisContext.gold_implication)}</p>
            </section>
          </div>
          <section className="border-t border-[var(--border-faint)] px-3 py-3">
            <div className="flex items-center gap-2">
              <CheckCircle2 size={14} className="text-[var(--info)]" />
              <h3 className="fa-card-title">需要确认的变量</h3>
              <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-5)]">{analysisContext.confirmation_variables.length} 项</span>
            </div>
            <div className="mt-2 grid gap-x-5 gap-y-1.5 md:grid-cols-2">
              {analysisContext.confirmation_variables.map((item, index) => (
                <div key={`${index}:${item}`} className="flex items-start gap-2 text-[length:var(--type-body-sm)] leading-5 text-[var(--fg-3)]">
                  <span className="fa-num mt-0.5 shrink-0 text-[var(--fg-5)]">{String(index + 1).padStart(2, "0")}</span>
                  <span>{readableWarning(item)}</span>
                </div>
              ))}
            </div>
          </section>
          {domainCards.length > 0 ? (
            <section className="border-t border-[var(--border-faint)] px-3 py-3" aria-label="分专题赔率解读">
              <div className="flex items-center justify-between gap-2">
                <h3 className="fa-card-title">分专题赔率解读与传统市场参照</h3>
                <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-5)]">{domainCards.length} 个核心专题</span>
              </div>
              <div className="market-odds-domain-grid mt-2.5">
                {domainCards.map((card) => {
                  const theme = oddsThemeTone(card.group_key);
                  return (
                  <article key={card.group_key} className="market-odds-domain-card" data-theme={theme}>
                    <header className="market-odds-domain-card__head">
                      <h4><i className="market-odds-theme-dot" aria-hidden="true" />{card.title}</h4>
                      <span className="fa-num">
                        {card.accepted_count}/{card.item_count} 条已核验
                      </span>
                    </header>
                    <p className="market-odds-domain-card__lead">{card.lead_signal}</p>
                    {card.top_movers.length > 0 ? (
                      <div className="market-odds-domain-card__movers">
                        {card.top_movers.map((mover) => {
                          const delta24 = formatOddsDeltaPp(mover.change_24h);
                          const delta1w = formatOddsDeltaPp(mover.change_1w);
                          return (
                            <div key={mover.item_id} className="market-odds-domain-card__mover-row">
                              <span className="market-odds-domain-card__mover-label text-[var(--fg-2)]" title={mover.outcome_label}>
                                {mover.outcome_label}
                              </span>
                              <span className="flex shrink-0 items-center gap-1.5 fa-num">
                                <strong className="text-[var(--fg-1)]">{(mover.probability * 100).toFixed(1)}%</strong>
                                {delta24 ? (
                                  <span
                                    className={`market-odds-delta-chip ${
                                      (mover.change_24h ?? 0) > 0 ? "is-up" : (mover.change_24h ?? 0) < 0 ? "is-down" : ""
                                    }`}
                                  >
                                    24h {delta24}
                                  </span>
                                ) : null}
                                {delta1w ? (
                                  <span className="text-[11px] text-[var(--fg-5)]">7d {delta1w}</span>
                                ) : null}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    ) : null}
                    <dl className="market-odds-domain-card__meta">
                      <div>
                        <dt>传统市场参照</dt>
                        <dd>{card.traditional_market_reference}</dd>
                      </div>
                      <div>
                        <dt>对黄金传导</dt>
                        <dd>{card.gold_transmission}</dd>
                      </div>
                    </dl>
                  </article>
                  );
                })}
              </div>
            </section>
          ) : null}
        </div>
      ) : evidence.analysis_context ? (
        <div data-testid="odds-analysis-unverified" className="border-b border-[var(--border-faint)] px-3 py-3">
          <div className="flex items-center gap-2">
            <h3 className="fa-card-title">赔率结构解读</h3>
            <FAStatusPill tone="warn" dot={false}>暂不展示</FAStatusPill>
          </div>
          <p className="mt-2 fa-muted-text">分析上下文未通过当前快照、来源和条目资格核验；保留原始赔率证据，不展示当前分析结论。</p>
        </div>
      ) : null}

      {showFilterBar ? (
        <div className="market-odds-filter-bar border-b border-[var(--border-faint)] px-3 py-2.5">
          <div className="market-odds-filter-groups" role="tablist" aria-label="按主题筛选赔率分组">
            <button
              type="button"
              role="tab"
              aria-selected={activeGroupKey === "all"}
              className={`market-odds-filter-pill${activeGroupKey === "all" ? " is-active" : ""}`}
              onClick={() => setActiveGroupKey("all")}
            >
              全部分组 ({itemCount})
            </button>
            {evidence.groups.map((group) => (
              <button
                key={group.group_key}
                type="button"
                role="tab"
                aria-selected={activeGroupKey === group.group_key}
                className={`market-odds-filter-pill${activeGroupKey === group.group_key ? " is-active" : ""}`}
                onClick={() => setActiveGroupKey(group.group_key)}
              >
                {group.label} ({group.items.length})
              </button>
            ))}
          </div>
          <div className="market-odds-filter-tools">
            <label className="market-odds-search">
              <Search size={12} aria-hidden="true" />
              <input
                type="search"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="筛选事件 / 资产…"
                aria-label="筛选赔率条目"
              />
            </label>
            <div className="market-odds-status-pills">
              {[
                { key: "all", label: "全部条目" },
                { key: "qualified", label: "仅已核验" },
                { key: "review", label: "仅待复核" },
              ].map((option) => (
                <button
                  key={option.key}
                  type="button"
                  className={`market-odds-filter-pill${statusFilter === option.key ? " is-active" : ""}`}
                  onClick={() => setStatusFilter(option.key as "all" | "qualified" | "review")}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : null}

      {itemCount === 0 ? (
        <div className="border-b border-[var(--border-faint)] px-3 py-5 text-center">
          <p className="fa-card-title">暂无可展示的赔率条目</p>
          <p className="mt-1 fa-muted-text">图片证据尚不完整，赔率内容仍需复核。</p>
        </div>
      ) : visibleGroups.length === 0 ? (
        <div className="border-b border-[var(--border-faint)] px-3 py-5 text-center">
          <p className="fa-card-title">当前筛选条件下无匹配条目</p>
          <p className="mt-1 fa-muted-text">请清除关键词或切换回「全部分组」。</p>
        </div>
      ) : null}

      <div className={`grid grid-cols-1 items-start gap-3 p-3 ${visibleGroups.length === 1 ? "" : "xl:grid-cols-2"}`}>
        {visibleGroups.map((group) => {
          const groupTheme = oddsThemeTone(group.group_key);
          return (
          <section
            key={group.group_key}
            data-theme={groupTheme}
            className="market-odds-group-card w-full overflow-hidden rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)]"
          >
            <div className="flex items-center justify-between border-b border-[var(--border-faint)] px-2.5 py-2">
              <h3 className="fa-label flex items-center gap-1.5 font-semibold text-[var(--fg-2)]"><i className="market-odds-theme-dot" aria-hidden="true" />{group.label}</h3>
              <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-5)]">{group.items.length} 项</span>
            </div>
            <div className="divide-y divide-[var(--border-faint)]">
              {group.items.map((item) => {
                const itemQualified = qualifiedItemSet.has(item);
                const assetZh = oddsAssetLabel(item.asset);
                const delta24 = formatOddsDeltaPp(item.change_24h);
                const delta1w = formatOddsDeltaPp(item.change_1w);
                const liqText = formatUsdCompact(item.liquidity_usd);
                const volText = formatUsdCompact(item.volume_24h_usd);
                const barTheme = oddsThemeTone(group.group_key, item.asset);
                return (
                  <button
                    key={item.item_id}
                    type="button"
                    onClick={() => setSelected(item)}
                    className="group w-full px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <span className="flex items-start gap-3">
                      <span className="min-w-0 flex-1">
                        <span className="block text-[length:var(--type-body-sm)] font-medium text-[var(--fg-2)]">
                          {item.outcome_label}
                        </span>
                        <span className="mt-1 flex flex-wrap items-center gap-2 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                          <span>{assetZh ? `${assetZh} · ${item.asset}` : item.asset}</span>
                          <span className="fa-num">截至 {item.horizon_end || "未标注"}</span>
                          {delta24 ? (
                            <span
                              className={`market-odds-delta-chip fa-num ${
                                (item.change_24h ?? 0) > 0 ? "is-up" : (item.change_24h ?? 0) < 0 ? "is-down" : ""
                              }`}
                            >
                              24h {delta24}
                            </span>
                          ) : null}
                          {delta1w ? <span className="fa-num">7d {delta1w}</span> : null}
                          {liqText ? <span className="fa-num">流动性 {liqText}</span> : null}
                          {volText ? <span className="fa-num">24h量 {volText}</span> : null}
                          {itemQualified ? (
                            <span>已核验</span>
                          ) : item.extraction_status === "needs_review" ? (
                            <span className="font-semibold text-[var(--warn)]">待复核</span>
                          ) : (
                            <span className="font-semibold text-[var(--warn)]">未核验</span>
                          )}
                          {item.freshness_status && item.freshness_status !== "fresh" ? (
                            <span className="text-[var(--fg-5)]">
                              · {oddsFreshnessLabel(item.freshness_status)}
                            </span>
                          ) : null}
                        </span>
                      </span>
                      <span className="flex shrink-0 items-center gap-2">
                        <span className="fa-num text-[length:var(--type-kpi)] font-semibold text-[var(--fg-1)]">
                          {itemQualified
                            ? `${(item.probability * 100).toFixed(item.anchor_kind === "json" ? 1 : 0)}%`
                            : "概率未核验"}
                        </span>
                        <FileSearch size={13} className="text-[var(--fg-5)] group-hover:text-[var(--brand-hover)]" />
                      </span>
                    </span>
                    <span className="mt-1.5 block h-1 overflow-hidden rounded-[var(--radius-pill)] bg-[var(--bg-hover)]">
                      {itemQualified ? (
                        <span
                          className="market-odds-bar-fill block h-full rounded-[var(--radius-pill)]"
                          data-theme={barTheme}
                          style={{ width: `${Math.max(0, Math.min(100, item.probability * 100))}%` }}
                        />
                      ) : null}
                    </span>
                  </button>
                );
              })}
            </div>
          </section>
          );
        })}
      </div>

      {comparisons.length > 0 ? (
        <div className="border-t border-[var(--border-faint)] px-3 pb-3 pt-2">
          <div className="flex items-center gap-2">
            <h3 className="fa-label font-semibold text-[var(--fg-2)]">内部模型对照</h3>
            <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-5)]">{comparisons.length} 项已核验可比</span>
          </div>
          <div className="mt-1 divide-y divide-[var(--border-faint)]">
            {comparisons.map((comparison) => (
              <div
                key={`${comparison.external_item_id ?? "external"}:${comparison.internal_event_id ?? "internal"}`}
                className="flex flex-wrap items-center gap-2 py-1.5 text-[length:var(--type-body-sm)]"
              >
                <FAStatusPill tone={comparison.comparison_status === "supports" ? "up" : "warn"} dot={false}>
                  {comparison.comparison_status === "supports" ? "支持" : "冲突"}
                </FAStatusPill>
                <span className="fa-num text-[var(--fg-2)]">外部 {(comparison.external_probability * 100).toFixed(0)}%</span>
                <span className="fa-num text-[var(--fg-2)]">内部 {(comparison.internal_probability * 100).toFixed(0)}%</span>
                <span className="fa-num text-[var(--fg-4)]">差值 {(comparison.probability_gap * 100).toFixed(1)}pp</span>
                <span className="text-[var(--fg-5)]">禁止聚合</span>
              </div>
            ))}
          </div>
        </div>
      ) : rawComparisons.length > 0 ? (
        <p data-testid="odds-comparison-unverified" className="border-t border-[var(--border-faint)] px-3 pb-3 pt-2 fa-muted-text">
          内部模型对照未通过同事件、时间和资格核验，暂不展示支持或冲突结论。
        </p>
      ) : null}

      <MarketOddsEvidenceDrawer
        item={selected}
        parserVersion={evidence.parser_version}
        schemaVersion={evidence.feature_schema_version}
        onClose={() => setSelected(null)}
      />
    </section>
  );
}
