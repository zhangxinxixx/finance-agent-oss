import { useEffect, useState } from "react";
import { ImageOff, X } from "lucide-react";
import type { MarketOddsEvidenceItemView } from "@/types/reports";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import {
  formatOddsDeltaPp,
  formatUsdCompact,
  oddsAssetLabel,
  oddsBlockReasonLabel,
  oddsFreshnessLabel,
  oddsProbabilitySemanticsLabel,
  validProbability,
} from "@/components/market-monitor/marketOddsQuality";

export function MarketOddsEvidenceDrawer({
  item,
  parserVersion,
  schemaVersion,
  onClose,
}: {
  item: MarketOddsEvidenceItemView | null;
  parserVersion: string;
  schemaVersion: string;
  onClose: () => void;
}) {
  const [imageFailed, setImageFailed] = useState(false);

  useEffect(() => {
    setImageFailed(false);
  }, [item?.item_id]);

  useEffect(() => {
    if (!item) return undefined;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [item, onClose]);

  if (!item) return null;

  const sourceUrl = item.event_url
    || item.source_url
    || item.source_refs
      .map((ref) => ref.url ?? ref.source_url)
      .find((value): value is string => typeof value === "string" && /^https?:\/\//.test(value));
  const assetZh = oddsAssetLabel(item.asset);
  const isJsonPrimary = item.anchor_kind === "json";
  const canRenderImage = !isJsonPrimary && Boolean(item.image_url) && item.image_available !== false && !imageFailed;
  const blockReasons = item.analysis_block_reasons ?? [];
  const bboxLabel = Array.isArray(item.bbox) && item.bbox.length === 4 ? `[${item.bbox.join(", ")}]` : "未标注";
  const delta24 = formatOddsDeltaPp(item.change_24h);
  const delta1w = formatOddsDeltaPp(item.change_1w);
  const liqText = formatUsdCompact(item.liquidity_usd);
  const volText = formatUsdCompact(item.volume_24h_usd);

  return (
    <div
      className="fixed inset-0 z-[210] flex justify-end bg-[var(--bg-overlay,rgba(15,23,36,0.45))]"
      role="dialog"
      aria-modal="true"
      aria-label="赔率证据"
    >
      <button type="button" className="min-w-0 flex-1" aria-label="关闭赔率证据" onClick={onClose} />
      <aside className="h-full w-full max-w-lg overflow-y-auto border-l border-[var(--border)] bg-[var(--bg-card)] p-4 shadow-xl">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="fa-section-title">赔率证据详情</h2>
            <p className="text-[11.5px] text-[var(--fg-5)]">外部单源补充证据 · 只读审计溯源</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="fa-icon-button"
            aria-label="关闭赔率证据"
            title="关闭"
          >
            <X size={15} />
          </button>
        </div>

        <dl className="mt-4 grid grid-cols-[7.5rem_minmax(0,1fr)] gap-x-3 gap-y-2.5 text-[length:var(--type-body-sm)]">
          <dt className="text-[var(--fg-5)]">事件描述</dt>
          <dd className="font-medium text-[var(--fg-1)]">{item.outcome_label}</dd>

          <dt className="text-[var(--fg-5)]">归属标的</dt>
          <dd className="text-[var(--fg-2)]">
            {assetZh ? `${assetZh}（${item.asset}）` : item.asset}
          </dd>

          <dt className="text-[var(--fg-5)]">原始概率读数</dt>
          <dd className="fa-num font-semibold text-[var(--fg-1)]">
            {validProbability(item.probability) ? `${(item.probability * 100).toFixed(1)}%` : "概率未核验"}
            {delta24 ? ` · 24h ${delta24}` : ""}
            {delta1w ? ` · 7d ${delta1w}` : ""}
          </dd>

          {isJsonPrimary ? (
            <>
              <dt className="text-[var(--fg-5)]">盘口与流动性</dt>
              <dd className="fa-num text-[var(--fg-2)]">
                {item.best_bid != null && item.best_ask != null
                  ? `买 ${(item.best_bid * 100).toFixed(1)}% / 卖 ${(item.best_ask * 100).toFixed(1)}%`
                  : "盘口未提供"}
                {item.spread_pp != null ? ` · 价差 ${item.spread_pp.toFixed(1)}pp` : ""}
                {liqText ? ` · 流动性 ${liqText}` : ""}
                {volText ? ` · 24h量 ${volText}` : ""}
              </dd>
            </>
          ) : null}

          <dt className="text-[var(--fg-5)]">事件期限</dt>
          <dd className="fa-num text-[var(--fg-2)]">
            {item.horizon_start || "未标注"} → {item.horizon_end || "未标注"}
          </dd>

          <dt className="text-[var(--fg-5)]">观测时点</dt>
          <dd className="fa-num text-[var(--fg-2)]">{item.observed_at || "未提供"}</dd>

          <dt className="text-[var(--fg-5)]">时效与资格</dt>
          <dd className="space-y-1 text-[var(--fg-2)]">
            <div>
              {oddsFreshnessLabel(item.freshness_status)} ·{" "}
              {item.analysis_eligible ? "符合现时对照资格" : "暂不参与现时方向对照"}
            </div>
            {blockReasons.length > 0 ? (
              <div className="text-[11.5px] text-[var(--warn)]">
                受限原因：{blockReasons.map(oddsBlockReasonLabel).join("；")}
              </div>
            ) : null}
          </dd>

          <dt className="text-[var(--fg-5)]">概率口径</dt>
          <dd className="text-[var(--fg-2)]">
            {oddsProbabilitySemanticsLabel(item.probability_semantics)}
          </dd>

          <dt className="text-[var(--fg-5)]">证据锚点</dt>
          <dd className="fa-num text-[var(--fg-2)]">
            {isJsonPrimary
              ? `JSON 指针 ${item.source_locator || "—"} · 合约 ${item.contract_id || "—"}${item.source_sha256 ? ` · SHA ${item.source_sha256.slice(0, 10)}` : ""}`
              : `页码 ${item.page_no ?? "—"} · 图号 ${item.figure_id || "—"}`}
            {typeof item.extraction_confidence === "number"
              ? ` · 置信 ${(item.extraction_confidence * 100).toFixed(0)}%`
              : ""}
          </dd>

          {item.settlement_rule_excerpt ? (
            <>
              <dt className="text-[var(--fg-5)]">结算规则摘要</dt>
              <dd className="break-words text-[var(--fg-3)]">{item.settlement_rule_excerpt}</dd>
            </>
          ) : null}

          <dt className="text-[var(--fg-5)]">原文识别</dt>
          <dd className="break-words text-[var(--fg-2)]">{item.ocr_text || "未提供"}</dd>

          <dt className="text-[var(--fg-5)]">来源</dt>
          <dd>
            {sourceUrl ? (
              <a
                className="font-semibold text-[var(--brand-hover)]"
                href={sourceUrl}
                target="_blank"
                rel="noreferrer"
              >
                打开原始来源
              </a>
            ) : (
              <span className="text-[var(--fg-4)]">来源引用已记录（未公开外链）</span>
            )}
          </dd>
        </dl>

        <details className="mt-3 rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-panel)] px-3 py-2 text-[10px] text-[var(--fg-5)]">
          <summary className="cursor-pointer">查看图像与解析依据</summary>
          <div className="mt-2">
            <EvidenceRecordActions
              label="脱敏图像解析记录"
              url={sourceUrl}
              record={{
                page_no: item.page_no,
                figure_id: item.figure_id,
                bbox: item.bbox,
                parser_version: parserVersion,
                schema_version: schemaVersion,
              }}
            />
          </div>
        </details>

        {canRenderImage ? (
          <figure className="mt-4 overflow-hidden rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)]">
            <img
              src={item.image_url!}
              alt={`${item.outcome_label} 证据裁剪图`}
              className="max-h-[38rem] w-full object-contain"
              onError={() => setImageFailed(true)}
            />
            <figcaption className="border-t border-[var(--border-faint)] px-2 py-1 text-[length:var(--type-caption)] text-[var(--fg-5)]">
              {item.image_kind === "figure_crop" ? "模型图表裁剪图" : "原始页面图"}
            </figcaption>
          </figure>
        ) : isJsonPrimary ? (
          <div className="mt-4 rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] p-3 text-[12px] text-[var(--fg-3)]">
            <div className="font-semibold text-[var(--fg-2)]">一手 JSON 合约字节级锚定</div>
            <p className="mt-1 leading-5">
              本条概率来自 Polymarket Gamma 原始响应归档（指针 <code className="fa-num">{item.source_locator}</code>
              {item.source_sha256 ? <>，SHA-256 <code className="fa-num">{item.source_sha256.slice(0, 12)}</code></> : null}
              ），可直接点击上方链接核验原始合约盘口与结算条款。
            </p>
          </div>
        ) : (
          <div className="mt-4 flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] p-3 text-[12px] text-[var(--fg-4)]">
            <ImageOff size={15} className="mt-0.5 shrink-0 text-[var(--fg-5)]" />
            <div className="space-y-1">
              <div className="font-semibold text-[var(--fg-2)]">裁剪图未在当前输出目录发布</div>
              <p className="leading-5">
                为严格隔离采集层目录，网页端仅展示已随报告输出包发布的图像；坐标与识别文字已完整归档（页码{" "}
                {item.page_no ?? "—"} · 图号 {item.figure_id || "—"} · 边界框 {bboxLabel}）。
              </p>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}
