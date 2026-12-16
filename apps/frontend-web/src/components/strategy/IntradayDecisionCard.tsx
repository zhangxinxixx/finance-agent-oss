import { useState } from "react";
import type {
  ActiveLevelInteraction,
  AdsNumber,
  BatchSlot,
  DecisionCard,
  LiveQuoteProjection,
  Playbook,
} from "@/types/intraday-plan";
import {
  actionLabels,
  band,
  formatLevelId,
  judgmentTone,
  label,
  rawValue,
  sourceLabel,
  time,
  value,
} from "./intradayPlanLabels";
import { IntradaySpotLevelRail } from "./IntradaySpotLevelRail";
import { IntradayPaPanel } from "./IntradayPaPanel";

function Metric({
  name,
  children,
  emphasis,
  tone,
}: {
  name: string;
  children: React.ReactNode;
  emphasis?: boolean;
  tone?: string;
}) {
  return (
    <div
      className={emphasis ? "intraday-metric intraday-emphasis" : "intraday-metric"}
      data-tone={tone}
    >
      <dt>{name}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function playbookTitle(book: Playbook) {
  const confirm = book.confirmation_strategy;
  return (
    label(book.primary_strategy) +
    (confirm && confirm !== book.primary_strategy ? `（${label(confirm)}确认）` : "")
  );
}

function toNum(v?: AdsNumber): number | null {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export function IntradayDecisionCard({
  card,
  batch,
  quote,
  cost,
  historical,
  stale,
  activeLevels,
  onReview,
}: {
  card: DecisionCard;
  batch: BatchSlot;
  quote?: LiveQuoteProjection;
  cost?: AdsNumber;
  historical: boolean;
  stale?: boolean;
  activeLevels?: ActiveLevelInteraction[];
  onReview?: () => void;
}) {
  const [choice, setChoice] = useState<string | null>(null);
  const [showAllTraversed, setShowAllTraversed] = useState(false);

  const book =
    card.playbooks.find((b) => b.opportunity_id === choice) ??
    card.playbooks.find((b) => b.opportunity_id === quote?.opportunity_id) ??
    card.playbooks[0];

  const nums = book?.execution_numbers;
  const expiry = book?.invalidation_and_expiry;
  const planExpiry = card.invalidation_and_expiry;
  const pos = card.active_position;
  const judgment = card.current_judgment;
  const changes = card.what_changed;
  const state = card.action_now.state;
  const [title, reason] = actionLabels[state] ?? ["状态待核验", state];
  const actionTone = judgmentTone(state);

  const leadQuote = quote && book?.opportunity_id === quote.opportunity_id ? quote : undefined;
  const bookCost = leadQuote || !book ? cost : nums?.estimated_cost_usd_per_oz;
  const bookRR = nums && "live_rr_at_latest_spot" in nums ? nums.live_rr_at_latest_spot : nums?.live_rr;
  const rr = leadQuote ? leadQuote.live_rr_at_latest_spot : bookRR;

  const spotVal = quote ? quote.latest_spot_price : nums?.live_spot_price;
  const spotTime = quote ? quote.latest_spot_closed_at : nums?.live_quote_at;
  const spotNum = toNum(spotVal);
  const protVal = expiry ? expiry.h1_protection_level : judgment?.h1_protection_level;

  const entryLowNum = toNum(nums?.entry_zone_low);
  const entryHighNum = toNum(nums?.entry_zone_high);
  const stopNum = toNum(nums?.stop_price);
  const entryRef =
    entryLowNum != null && entryHighNum != null
      ? (entryLowNum + entryHighNum) / 2
      : entryLowNum ?? entryHighNum;
  const plannedStopDist =
    entryRef != null && stopNum != null ? Math.abs(entryRef - stopNum) : null;
  const entryGap =
    entryRef != null && spotNum != null ? entryRef - spotNum : null;

  const traversed = changes?.traversed_levels ?? [];
  const visibleTraversed = showAllTraversed ? traversed : traversed.slice(0, 4);
  const hiddenTraversedCount = Math.max(0, traversed.length - visibleTraversed.length);
  const hasPlaybooks = card.playbooks.length > 0;
  const anchorMeta = book?.anchor_zone_id ? formatLevelId(book.anchor_zone_id) : null;

  return (
    <article
      className="intraday-card"
      aria-label={historical ? "封存决策卡" : stale ? "上次决策卡" : "当前日内决策卡"}
    >
      {/* ── Top Command Band: Fuses Verdict + 4-Col Alignment + Live Spot on Widescreen ── */}
      <div className="sheet-command-band">
        <header className="intraday-action" data-state={state} data-tone={actionTone}>
          <div className="sheet-verdict">
            <div className="sheet-verdict-meta">
              <span>
                #{batch.sequence_no} {label(batch.slot_code)}
              </span>
              <span>·</span>
              <span>有效至 {time(planExpiry?.valid_until)} CST</span>
              {historical && (
                <>
                  <span>·</span>
                  <span>历史封存</span>
                </>
              )}
              {stale && !historical && (
                <>
                  <span>·</span>
                  <span>上次读取</span>
                </>
              )}
              <span>·</span>
              <span>模拟对照，不会下单</span>
            </div>
            <div className="sheet-verdict-main">
              <h1>{title}</h1>
              <p className="sheet-verdict-reason">
                {reason}
                {state === "WAIT_H1_RECOVERY" && (
                  <>
                    {" "}
                    <strong>收复位 {value(card.action_now.recovery_level)}</strong>
                  </>
                )}
              </p>
            </div>
          </div>

          <div className="sheet-spot" title={rawValue(spotVal)}>
            <span className="sheet-spot-label">
              {historical ? "封存批次现货" : "XAUUSD 闭合现货"}
            </span>
            <div className="sheet-spot-price">
              <strong>{value(spotVal)}</strong>
              <span>USD/oz</span>
            </div>
            <span className="sheet-spot-time">
              {time(spotTime)} CST{!historical && quote?.source ? ` · ${sourceLabel(quote.source)}` : ""}
            </span>
          </div>
        </header>

        <section className="sheet-alignment" aria-label="当前判断">
          <h2 className="sr-only">当前判断</h2>
          <dl className="intraday-alignment">
            <Metric name="宏观主线" tone={judgmentTone(judgment?.macro_bias)}>
              <span className="sheet-align-val" data-tone={judgmentTone(judgment?.macro_bias)}>
                {label(judgment?.macro_bias)}
              </span>
              <small className="sheet-align-driver" title={judgment?.dominant_driver ?? undefined}>
                {judgment?.dominant_driver
                  ? judgment.dominant_driver
                  : `改判：${judgment?.revision_triggers?.join("、") || "暂未触发新阈值"}`}
              </small>
            </Metric>

            <Metric name="4H 背景" tone={judgmentTone(judgment?.h4_trend)}>
              <span className="sheet-align-val" data-tone={judgmentTone(judgment?.h4_trend)}>
                {label(judgment?.h4_trend)}
              </span>
              <small>主障碍 {value(judgment?.h4_major_obstacle)}</small>
            </Metric>

            <Metric name="1H 结构" tone={judgmentTone(judgment?.h1_regime)}>
              <span className="sheet-align-val" data-tone={judgmentTone(judgment?.h1_regime)}>
                {label(judgment?.h1_regime)}
              </span>
              <small title={rawValue(judgment?.h1_protection_level)}>
                保护位 {value(judgment?.h1_protection_level)}
                {judgment?.h1_recovery_level != null ? ` · 收复 ${value(judgment.h1_recovery_level)}` : ""}
              </small>
            </Metric>

            <Metric name="方向与策略许可" tone={judgmentTone(judgment?.allowed_direction)}>
              <span className="sheet-align-val" data-tone={judgmentTone(judgment?.allowed_direction)}>
                {label(judgment?.allowed_direction)}
              </span>
              <small>
                {judgment?.intraday_range_extended ? (
                  <span className="intraday-warning">&gt;1.3×日ATR · 波幅延伸</span>
                ) : hasPlaybooks ? (
                  `本批冻结 ${card.playbooks.length} 套候选 · 常规波幅`
                ) : (
                  "当批方向许可口径 · 常规波幅"
                )}
              </small>
            </Metric>
          </dl>
        </section>
      </div>

      {/* ── Adaptive 5-Slot Swiss Grid (2-col <=1519px | 3-col 1520-2039px | 4-col >=2040px) ── */}
      <div className="intraday-body has-analysis-slot">
        <section className="sheet-section sheet-slot-playbooks">
            <div className="sheet-section-head">
              <h2>
                执行策略单{" "}
                <small>{book ? `${playbookTitle(book)} · USD/oz` : "本批暂无候选剧本 · USD/oz"}</small>
              </h2>
              <span className="sheet-meta-mono">
                {hasPlaybooks ? `${card.playbooks.length} 套冻结候选` : "等待结构与宏观一致获许"}
              </span>
            </div>

            {hasPlaybooks && (
              <div className="sheet-tickets" data-count={card.playbooks.length}>
                {card.playbooks.map((b) => {
                  const selected = book === b;
                  const dirTone =
                    b.direction?.toLowerCase() === "long"
                      ? "support"
                      : b.direction?.toLowerCase() === "short"
                        ? "pressure"
                        : "neutral";
                  const bNums = b.execution_numbers;
                  const bAnchor = b.anchor_zone_id ? formatLevelId(b.anchor_zone_id) : null;
                  return (
                    <button
                      key={b.opportunity_id}
                      type="button"
                      className="sheet-ticket-tab"
                      aria-pressed={selected}
                      data-selected={selected}
                      onClick={() => setChoice(b.opportunity_id)}
                    >
                      <span className="sheet-ticket-top">
                        <span className="sheet-ticket-name">
                          <em className="sheet-rank">
                            {b.role_rank === "secondary" ? "备选" : b.role_rank === "primary" ? "主选" : "候选"}
                          </em>
                          <strong>{playbookTitle(b)}</strong>
                        </span>
                        <span className="sheet-dir-text" data-tone={dirTone}>
                          {label(b.direction)} · {label(b.lifecycle_status)}
                        </span>
                      </span>
                      <span className="sheet-ticket-summary">
                        <span>
                          入场 <b>{band(bNums?.entry_zone_low, bNums?.entry_zone_high)}</b>
                        </span>
                        <span>
                          止损 <b>{value(bNums?.stop_price)}</b>
                        </span>
                        <span>
                          TP1 <b>{value(bNums?.tp1_price)}</b>
                        </span>
                        <span className="sheet-ticket-rr">
                          RR <b>{value(bNums?.planned_rr_at_mid)}</b>
                        </span>
                      </span>
                      {bAnchor && (
                        <span className="sheet-ticket-anchor">
                          锚定：{bAnchor.title}
                          {bAnchor.detail ? ` (${bAnchor.detail})` : ""} · {label(b.price_status)}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}

            {/* Order-Ticket Execution Parameters */}
            <dl className={hasPlaybooks ? "intraday-numbers is-expanded" : "intraday-numbers is-compact"}>
              <Metric name="入场区">
                {band(nums?.entry_zone_low, nums?.entry_zone_high)}
                {entryGap != null && (
                  <small>距现价 {entryGap >= 0 ? `+${entryGap.toFixed(2)}` : entryGap.toFixed(2)}</small>
                )}
              </Metric>
              <Metric name="最差可接受价" emphasis>
                {value(nums?.worst_acceptable_price)}
                <small>{book ? "超价不追" : "—"}</small>
              </Metric>
              <Metric name="15m 止损 / 距离">
                {value(nums?.stop_price)} / {value(nums?.stop_distance_usd)}
                <small>
                  {plannedStopDist != null ? `入场止损距 ${plannedStopDist.toFixed(2)} · ` : ""}上限 $20
                </small>
              </Metric>
              <Metric name="TP1 / TP2">
                {value(nums?.tp1_price)} / {value(nums?.tp2_price)}
                <small>TP1 平半后移损</small>
              </Metric>
              <Metric name="计划 RR · 中点 / 最差">
                {value(nums?.planned_rr_at_mid)} / {value(nums?.planned_rr_at_worst)}
                <small>下限 1.50R</small>
              </Metric>
              <Metric name={historical ? "封存报价 RR" : "最新报价 RR"} emphasis>
                {value(rr)}
                <small>{book ? "按现价即时测算" : "—"}</small>
              </Metric>
              <Metric name={historical ? "批次闭合现货" : "最新闭合现货"}>
                {value(spotVal)}
                <small>{time(spotTime)} CST</small>
              </Metric>
              <Metric name="成本假设">
                {bookCost != null && Number(bookCost) === 0 ? "默认 0 点差" : value(bookCost)}
                <small>规则口径</small>
              </Metric>
            </dl>

            {/* Concise Execution Trigger Rules for Active Playbook */}
            {book && (
              <div className="sheet-rules">
                <div className="sheet-rule-line">
                  <span className="sheet-rule-k">确认路径</span>
                  <span className="sheet-rule-v">
                    {book.confirmation_15m ?? "15m 确认暂缺"} → {book.trigger_5m ?? "5m 触发暂缺"}
                  </span>
                </div>
                <div className="sheet-rule-line">
                  <span className="sheet-rule-k">锚定与说明</span>
                  <span className="sheet-rule-v">
                    {anchorMeta ? `${anchorMeta.title}${anchorMeta.detail ? ` ${anchorMeta.detail}` : ""}` : "结构锚位"} ·{" "}
                    {label(book.price_status)}
                    {book.role_rank === "secondary" ? " · 主选取消后，须独立满足上述条件。" : ""}
                  </span>
                </div>
              </div>
            )}
          </section>

        {/* Section 2: Clean Institutional Key Levels Table */}
        <section className="sheet-section sheet-section--ladder sheet-slot-ladder">
          <IntradaySpotLevelRail
            spotPrice={spotVal}
            spotTime={spotTime}
            spotSource={historical ? undefined : quote?.source}
            protectionPrice={protVal}
            activeLevels={activeLevels}
            playbooks={card.playbooks}
          />
        </section>

        <div className="sheet-slot-analysis">
          <IntradayPaPanel key={batch.batch_id} analysis={card.pa_analysis} batch={batch} book={book} />
        </div>

        {/* Section 4: Risk Guardrails & Expiry */}
        <section className="sheet-side-section sheet-slot-risk">
            <div className="sheet-section-head">
              <h2>风控与有效期</h2>
              {onReview && <button type="button" className="sheet-text-btn" onClick={onReview}>查看模拟复盘 →</button>}
            </div>

            {pos && (
              <div className="intraday-position">
                <h3>模拟持仓管理 · {label(pos.direction)}</h3>
                <dl className="intraday-limits">
                  <Metric name="入场 / 锁定初始 1R">
                    {value(pos.entry_price)} / {value(pos.initial_r_usd)}
                  </Metric>
                  <Metric name="初始止损">{value(pos.initial_stop_price)}</Metric>
                  <Metric name="TP1 平半">
                    {pos.tp1_hit_at ? time(pos.tp1_hit_at) + " 已平半" : pos.tp1_hit_at === null ? "尚未触及" : "—"}
                  </Metric>
                  <Metric name="15m 跟踪止损">{value(pos.current_stop_price)}</Metric>
                </dl>
              </div>
            )}

            <dl className="intraday-limits">
              <Metric name="结构失效 · 收盘周期">
                {value(expiry?.stop_price)} / {expiry?.stop_basis ?? "—"}
              </Metric>
              <Metric name="1H 暂停保护位">{value(protVal)}</Metric>
              <Metric name="事件暂停起点">
                {time(expiry && "event_pause_start" in expiry ? expiry.event_pause_start : planExpiry?.event_pause_start)}
              </Metric>
              <Metric name="计划有效至 · 北京时间">{time(planExpiry?.valid_until)}</Metric>
              {book && <Metric name="所选剧本有效至">{time(expiry?.valid_until)}</Metric>}
            </dl>
          </section>

        {/* Section 5: Batch Diff & Traversed Levels */}
        <section className="sheet-side-section sheet-slot-diff">
          <div className="sheet-section-head">
            <h2>批次变更与出清</h2>
              {traversed.length > 0 && <span className="sheet-meta-mono">已出清 {traversed.length} 位</span>}
            </div>

            <div className="sheet-diff-rows">
              <div className="sheet-diff-item">
                <span>上批结算</span>
                {changes?.previous_settlement?.length ? (
                  <ul>
                    {changes.previous_settlement.map((item) => (
                      <li key={item.opportunity_id}>
                        <strong>{label(item.lifecycle_status)}</strong> · {item.opportunity_id} {item.audit_note}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>暂无结算记录</p>
                )}
              </div>
              <div className="sheet-diff-item">
                <span>新增证据</span>
                {changes?.new_evidence?.length ? (
                  <ul>
                    {changes.new_evidence.map((s, i) => (
                      <li key={i}>{s}</li>
                    ))}
                  </ul>
                ) : (
                  <p>暂无新增记录</p>
                )}
              </div>
              {judgment?.revision_triggers && judgment.revision_triggers.length > 0 && (
                <div className="sheet-diff-item">
                  <span>改判条件</span>
                  <ul>
                    {judgment.revision_triggers.slice(0, 2).map((t, i) => (
                      <li key={i}>{t}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {traversed.length > 0 && (
              <div className="sheet-traversed">
                <div className="sheet-traversed-head">
                  <span>已走穿出清</span>
                  {traversed.length > 4 && (
                    <button
                      type="button"
                      className="sheet-text-btn"
                      onClick={() => setShowAllTraversed((v) => !v)}
                    >
                      {showAllTraversed ? "收起" : `其余 ${hiddenTraversedCount} 位`}
                    </button>
                  )}
                </div>
                <div className="sheet-traversed-list">
                  {visibleTraversed.map((id) => {
                    const formatted = formatLevelId(id);
                    return (
                      <del key={id} className="sheet-traversed-item" title={id}>
                        {formatted.title}
                        {formatted.detail ? ` ${formatted.detail}` : ""}
                      </del>
                    );
                  })}
                </div>
              </div>
            )}
          </section>
      </div>

      {/* ── Row 4: Quiet Monospace Provenance Footer ── */}
      <footer className="intraday-footer">
        <span>
          {historical ? "历史封存" : stale ? "上次读取" : "当前批次"} · #{batch.sequence_no} {label(batch.slot_code)} ·{" "}
          {time(batch.as_of)} CST
        </span>
        {quote?.source ? <span>报价来源 {sourceLabel(quote.source)}</span> : null}
      </footer>
    </article>
  );
}
