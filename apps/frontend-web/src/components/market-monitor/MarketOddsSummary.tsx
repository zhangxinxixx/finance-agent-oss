import { readableWarning } from "@/lib/researchReading";
import { FACard } from "@/components/shared/FACard";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type { MarketOddsEvidenceViewModel } from "@/types/reports";
import {
  acceptedAnalysisReady,
  formatOddsDeltaPp,
  oddsAssetLabel,
  oddsDataDate,
  oddsEvidenceAccepted,
  oddsSnapshotDate,
  oddsSourceKindLabel,
  oddsSourceLabel,
  qualifiedOddsComparisons,
  topOddsItems,
} from "./marketOddsQuality";

function formatTraditionalRefValue(value: string | number | null | undefined, unit: string | null | undefined): string {
  if (value == null) return "缺失";
  const u = (unit ?? "").trim();
  if (typeof value === "number" && Number.isFinite(value)) {
    const formatted = value.toLocaleString("en-US", { maximumFractionDigits: 2 });
    if (!u) return formatted;
    return u === "%" ? `${formatted}%` : `${formatted} ${u}`;
  }
  const text = String(value).trim();
  if (!u || text.includes(u)) return text;
  return u === "%" ? `${text}%` : `${text} ${u}`;
}

function oddsItemBarTone(asset: string, groupKey?: string | null): string {
  const key = `${groupKey ?? ""} ${asset}`.toUpperCase();
  if (/POLICY|FED|RATE|TREASURY|US10Y|US02Y|SOFR/.test(key)) return "blue";
  if (/OIL|BRENT|WTI|ENERGY|CRUDE/.test(key)) return "rose";
  if (/XAU|XAG|GOLD|SILVER|PRECIOUS/.test(key)) return "gold";
  if (/GEO|WAR|TARIFF|MACRO|CPI|GDP|RECESSION|INFLATION/.test(key)) return "purple";
  return "gold";
}

function refChangeDirection(changeText: string | null | undefined): "up" | "down" | undefined {
  if (!changeText) return undefined;
  const match = /([+\-−])(\d+(?:\.\d+)?)/.exec(changeText);
  if (!match || Number(match[2]) === 0) return undefined;
  return match[1] === "+" ? "up" : "down";
}

export function MarketOddsSummary({ evidence, now }: { evidence: MarketOddsEvidenceViewModel; now?: number }) {
  const date = oddsDataDate(evidence) || "日期未提供";
  const snapshot = oddsSnapshotDate(evidence, now);
  const stale = snapshot.status === "stale";
  const dateVerified = snapshot.status === "recent" || stale;
  const accepted = oddsEvidenceAccepted(evidence);
  const items = dateVerified ? topOddsItems(evidence) : [];
  const allItems = evidence.groups.flatMap((group) => group.items);
  const acceptedItemCount = allItems.filter((item) => item.extraction_status === "accepted").length;
  const reviewItemCount = allItems.filter((item) => item.extraction_status === "needs_review").length;
  const comparisons = qualifiedOddsComparisons(evidence, now);
  const supports = comparisons.filter((item) => item.comparison_status === "supports").length;
  const conflicts = comparisons.filter((item) => item.comparison_status === "conflicts").length;
  const analysis = evidence.analysis_context;
  const acceptedAnalysis = analysis?.source === "accepted_agent_analysis" && analysis.quality_status === "accepted";
  const summary = acceptedAnalysisReady(evidence, now) ? analysis?.structure_summary : null;
  const traditionalRefs = evidence.traditional_references ?? [];
  const sourceKindLabel = oddsSourceKindLabel(evidence.source_kind);

  return (
    <div className="market-odds-summary" data-testid="odds-summary">
      <FACard
        className="market-odds-summary__context"
        title={
          evidence.headline
            ? evidence.headline
            : !accepted
              ? `${sourceKindLabel} · 只读待核验`
              : !dateVerified
                ? `${sourceKindLabel} · 日期未核验`
                : stale
                  ? `${sourceKindLabel} · 历史快照`
                  : `${sourceKindLabel} · 近期返回快照`
        }
        eyebrow={`${sourceKindLabel} · ${oddsSourceLabel(evidence.source_verification_status)} · 截至 ${date}`}
        accent={!accepted || !dateVerified || stale ? "warn" : "none"}
        density="compact"
        bodyClassName="space-y-2.5"
      >
        {!accepted ? (
          <p data-testid="odds-quality-unverified" className="text-[length:var(--type-body-sm)] text-[var(--warn)]">
            整体识别、来源或报告身份未通过核验；仅保留原始条目查阅，不生成概率摘要或观点对照。
          </p>
        ) : null}
        {!dateVerified ? (
          <p data-testid="odds-date-unverified" className="text-[length:var(--type-body-sm)] text-[var(--warn)]">
            日期未核验：{snapshot.status === "future" ? "快照时间晚于当前时间" : snapshot.status === "missing" ? "快照时点未提供" : "快照日期无效或日期字段不一致"}。不能视为最新市场赔率。
          </p>
        ) : null}
        {stale ? (
          <p data-testid="odds-stale" className="rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-[length:var(--type-body-sm)] font-semibold text-[var(--warn)]">
            赔率快照为 {date}，距今 {snapshot.ageDays} 天，仅作历史参考，不代表当前市场定价。
          </p>
        ) : null}
        <div className="market-odds-kpi-strip">
          <div className="market-odds-kpi-cell">
            <span>快照面板 / 条目</span>
            <strong className="fa-num">{evidence.panel_count} 面板 · {allItems.length} 项</strong>
          </div>
          <div className="market-odds-kpi-cell">
            <span>单条复核分布</span>
            <strong className="fa-num">{acceptedItemCount} 通过 · {reviewItemCount} 待复核</strong>
          </div>
          <div className="market-odds-kpi-cell">
            <span>事件分组</span>
            <strong className="fa-num">{evidence.groups.length} 组</strong>
          </div>
          <div className="market-odds-kpi-cell">
            <span>同口径模型对照</span>
            <strong className="fa-num">{comparisons.length} 项</strong>
          </div>
        </div>
        {summary ? (
          <p className="text-[length:var(--type-body)] leading-5 text-[var(--fg-1)]">{readableWarning(summary)}</p>
        ) : (
          <p className="text-[length:var(--type-body)] leading-5 text-[var(--fg-3)]">
            {acceptedAnalysis ? "已返回结构解读，但快照或条目资格不足，暂不作为当前解读展示。" : "后端未返回已验收的结构解读；仅展示原始赔率读数，不补写影响结论。"}
          </p>
        )}
        {traditionalRefs.length > 0 ? (
          <div className="market-odds-ref-strip" aria-label="传统市场参照">
            {traditionalRefs.slice(0, 8).map((ref) => {
              const changeDir = refChangeDirection(ref.change_text);
              return (
              <div key={ref.key} className="market-odds-ref-chip" data-stale={ref.status === "stale" ? "true" : undefined}>
                <span className="market-odds-ref-chip__label">
                  {ref.label}
                  {ref.status === "stale" ? <em className="market-odds-ref-stale"> · 陈旧</em> : null}
                </span>
                <strong className="fa-num">
                  {formatTraditionalRefValue(ref.value, ref.unit)}
                </strong>
                <small className="fa-num">
                  {ref.change_text ? <span data-delta={changeDir}>{ref.change_text}</span> : null}
                  {ref.change_text && ref.observed_at ? " · " : null}
                  {ref.observed_at ? <span className="whitespace-nowrap">{ref.observed_at.slice(0, 10)}</span> : null}
                </small>
              </div>
              );
            })}
          </div>
        ) : null}
        <p className="text-[length:var(--type-caption)] text-[var(--fg-5)]">
          外部辅助证据；各条概率属于不同事件与期限，不可相互比较胜算，不可相加或合成方向。
        </p>
      </FACard>

      <FACard
        className="market-odds-summary__readings"
        title={evidence.source_kind === "polymarket_primary_odds" ? "核心异动与高概率合约" : "事件概率"}
        eyebrow={`按核验读数排列 · 前 ${items.length} 项`}
        density="compact"
        bodyClassName="market-odds-summary__items"
      >
        {items.length === 0 ? (
          <p className="text-[length:var(--type-body-sm)] text-[var(--fg-4)]">暂无已识别且通过复核的赔率条目。</p>
        ) : (
          items.map((item) => {
            const assetZh = oddsAssetLabel(item.asset);
            const delta24 = formatOddsDeltaPp(item.change_24h);
            const barTone = oddsItemBarTone(item.asset, item.group_key);
            return (
              <div key={item.item_id} data-testid="odds-top-item" className="space-y-1.5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="text-[length:var(--type-body)] font-medium leading-snug text-[var(--fg-1)]">
                      {item.outcome_label}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                      <span className="market-odds-asset-chip" data-theme={barTone}>
                        {assetZh ? `${assetZh} · ${item.asset}` : item.asset}
                      </span>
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
                    </div>
                  </div>
                  <span className="fa-num shrink-0 text-[16px] font-semibold text-[var(--fg-1)]">
                    {(item.probability * 100).toFixed(1)}%
                  </span>
                </div>
                <span className="block h-1.5 overflow-hidden rounded-[var(--radius-pill)] bg-[var(--bg-hover)]">
                  <span
                    className="market-odds-bar-fill block h-full rounded-[var(--radius-pill)]"
                    data-theme={barTone}
                    style={{ width: `${Math.max(0, Math.min(100, item.probability * 100))}%` }}
                  />
                </span>
              </div>
            );
          })
        )}
      </FACard>

      <FACard
        className="market-odds-summary__comparison"
        title="系统观点对照"
        density="compact"
        bodyClassName="space-y-3"
      >
        {comparisons.length === 0 ? (
          <div className="space-y-2.5">
            <p data-testid="odds-no-comparison" className="text-[length:var(--type-body-sm)] leading-6 text-[var(--fg-3)]">
              暂无同事件、同定义的系统观点对照，不判断一致或冲突；也无历史序列，不显示“变化”。
            </p>
            <div className="market-odds-comparison-checklist">
              <div>
                <span>时效门槛</span>
                <strong>{snapshot.status === "recent" ? "3 日窗口内" : "历史归档（不纳入现时对照）"}</strong>
              </div>
              <div>
                <span>口径要求</span>
                <strong>同标的 / 同触发定义 / 同截止日 / 同观察窗（≤24h）</strong>
              </div>
            </div>
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <FAStatusPill tone="up" dot={false}>支持 {supports}</FAStatusPill>
              <FAStatusPill tone="warn" dot={false}>冲突 {conflicts}</FAStatusPill>
              <span className="text-[length:var(--type-caption)] text-[var(--fg-5)]">仅限完全可比项；禁止聚合</span>
            </div>
            {comparisons.slice(0, 3).map((item) => (
              <div key={`${item.external_item_id}:${item.internal_event_id}`} className="fa-num text-[length:var(--type-body-sm)] text-[var(--fg-3)]">
                {item.comparison_status === "supports" ? "支持" : "冲突"} · 外部 {(item.external_probability * 100).toFixed(0)}% / 内部 {(item.internal_probability * 100).toFixed(0)}% · 差 {(item.probability_gap * 100).toFixed(1)}pp
              </div>
            ))}
          </>
        )}
      </FACard>
    </div>
  );
}
