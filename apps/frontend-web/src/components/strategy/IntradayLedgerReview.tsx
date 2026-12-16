import { useContext, useEffect, useMemo, useState } from "react";
import { IntradayPaPanel } from "./IntradayPaPanel";
import { QueryClientContext } from "@tanstack/react-query";
import { useIntradayPlanDay } from "@/hooks/useIntradayPlan";
import type { AdsNumber, FrozenBatch } from "@/types/intraday-plan";
import { band, formatLevelId, judgmentTone, label, time, value } from "./intradayPlanLabels";

function todayBeijing(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const byType = Object.fromEntries(parts.map((p) => [p.type, p.value]));
  return `${byType.year}-${byType.month}-${byType.day}`;
}

function shiftDay(isoDay: string, deltaDays: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDay);
  if (!m) return isoDay;
  const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + deltaDays));
  return dt.toISOString().slice(0, 10);
}

function toNum(v?: AdsNumber): number | null {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function fixed2(v?: AdsNumber): string {
  const n = toNum(v);
  return n == null ? "—" : n.toFixed(2);
}

function fixedBand(low?: AdsNumber, high?: AdsNumber): string {
  const l = fixed2(low);
  const h = fixed2(high);
  if (l === "—" && h === "—") return "—";
  if (l === h) return l;
  return `${l}–${h}`;
}

function lifecycleTone(code?: string | null): string {
  switch (code) {
    case "TRIGGERED":
    case "OPEN":
    case "TRAILING_AFTER_TP1":
    case "CLOSED_AT_TP2":
    case "CLOSED_AT_TRAIL":
      return "support";
    case "INVALIDATED_STOP_ZONE":
    case "CANCELLED_H1_BROKEN":
    case "CLOSED_AT_STOP":
      return "pressure";
    case "MISSED_TARGET_REACHED_EARLY":
    case "PATTERN_CONFIRMED_PRICE_MISSED":
    case "WAITING_15M":
    case "ARMED_WAITING_5M":
      return "mixed";
    default:
      return "neutral";
  }
}

export type LedgerBatchSelection = { day: string; batchId: string };

function BoundLedgerReview({
  defaultDay,
  latestBatchId,
  initialBatch,
  mode,
}: {
  defaultDay?: string | null;
  latestBatchId: string;
  initialBatch?: LedgerBatchSelection;
  mode: "review" | "performance";
}) {
  const initialDay = initialBatch?.day || defaultDay || todayBeijing();
  const [selectedDay, setSelectedDay] = useState<string>(initialDay);
  const [userPickedDay, setUserPickedDay] = useState(Boolean(initialBatch));
  const [selectedBatchId, setSelectedBatchId] = useState<string | null>(initialBatch?.batchId ?? null);

  useEffect(() => {
    if (!userPickedDay && defaultDay && selectedDay !== defaultDay) {
      setSelectedDay(defaultDay);
    }
  }, [defaultDay, selectedDay, userPickedDay]);

  const query = useIntradayPlanDay(selectedDay, latestBatchId);
  const dto = query.data;
  const batches = dto?.batches ?? [];
  const opportunities = dto?.opportunities ?? [];
  const positions = dto?.positions ?? [];

  const activeBatch: FrozenBatch | null = useMemo(() => {
    if (!batches.length) return null;
    if (selectedBatchId) {
      return batches.find((b) => b.batch_id === selectedBatchId) ?? null;
    }
    // Default to the latest batch that had frozen playbooks, or the latest batch overall
    return [...batches].reverse().find((b) => b.decision_card?.playbooks?.length > 0) ?? batches[batches.length - 1];
  }, [batches, selectedBatchId]);

  const triggeredCount = opportunities.filter((o) => o.lifecycle_status === "TRIGGERED").length;
  const pendingCount = opportunities.filter(
    (o) => o.lifecycle_status === "WAITING_15M" || o.lifecycle_status === "ARMED_WAITING_5M",
  ).length;
  const closedPos = positions.filter((p) => (p.status ?? "").startsWith("CLOSED_"));
  const tpHitPos = positions.filter((p) => Boolean(p.tp1_hit_at) || p.status === "CLOSED_AT_TP2").length;
  const realizedValues = positions.map((p) => toNum(p.realized_r)).filter((n): n is number => n !== null);
  const totalRealizedR = realizedValues.length > 0 ? realizedValues.reduce((a, b) => a + b, 0) : null;

  const positionsSection = (
    <section className="ledger-section">
      <div className="sheet-section-head">
        <h2>
          模拟持仓与止盈止损流水
          <small>自动按闭合 K 线跟踪 TP1 平半、15m 移动止损、TP2 止盈与止损离场</small>
        </h2>
        <span className="sheet-meta-mono">{positions.length} 笔持仓</span>
      </div>

      {positions.length === 0 ? (
        <p className="ledger-quiet-note">
          {selectedDay} 尚无 5m 触发成交的模拟持仓。当候选单经 15m 收盘确认、且 5m 触发价未超过最差可接受价时，系统会在 15m 巡检中自动入账并全程追踪止盈止损。
        </p>
      ) : (
        <div className="ledger-table-wrap">
          <table className="ledger-table">
            <thead>
              <tr>
                <th>方向 / 开仓时间</th>
                <th>入场价</th>
                <th>初始止损 / 1R</th>
                <th>TP1 / 平半时点</th>
                <th>当前 15m 止损</th>
                <th>TP2</th>
                <th>剩余仓位</th>
                <th>状态 / 实现 R</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((pos) => {
                const rVal = toNum(pos.realized_r);
                const rem = toNum(pos.remaining_weight);
                return (
                  <tr key={pos.position_id}>
                    <td>
                      <strong data-tone={pos.direction?.toLowerCase() === "long" ? "support" : "pressure"}>
                        {label(pos.direction)}
                      </strong>
                      <span className="ledger-sub-mono">{time(pos.opened_at)}</span>
                    </td>
                    <td className="ledger-num">{fixed2(pos.entry_price)}</td>
                    <td className="ledger-num">
                      {fixed2(pos.initial_stop_price)} / {fixed2(pos.initial_r_usd)}
                    </td>
                    <td className="ledger-num">
                      {fixed2(pos.tp1_price)}
                      <span className="ledger-sub-mono">
                        {pos.tp1_hit_at ? `${time(pos.tp1_hit_at)} 已平半` : "未触及"}
                      </span>
                    </td>
                    <td className="ledger-num">{fixed2(pos.current_stop_price)}</td>
                    <td className="ledger-num">{fixed2(pos.tp2_price)}</td>
                    <td className="ledger-num">{rem != null ? `${Math.round(rem * 100)}%` : "—"}</td>
                    <td>
                      <span className="ledger-status" data-tone={lifecycleTone(pos.status)}>
                        {label(pos.status)}
                      </span>
                      <span className="ledger-sub-mono">
                        {rVal != null ? `${rVal >= 0 ? "+" : ""}${rVal.toFixed(2)}R` : "—"}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );

  const opportunitiesSection = (
    <section className="ledger-section">
      <div className="sheet-section-head">
        <h2>
          当日策略单复盘明细
          <small>冻结入场区、止损、目标位与最终结算结局</small>
        </h2>
        <span className="sheet-meta-mono">{opportunities.length} 张策略单</span>
      </div>

      {opportunities.length === 0 ? (
        <p className="ledger-quiet-note">当日尚无冻结候选策略单。</p>
      ) : (
        <div className="ledger-table-wrap">
          <table className="ledger-table">
            <thead>
              <tr>
                <th>主备 / 剧本</th>
                <th>方向 / 锚位</th>
                <th>入场区 / 最差价</th>
                <th>15m 止损</th>
                <th>TP1 / TP2</th>
                <th>计划 RR</th>
                <th>15m 确认 / 5m 触发</th>
                <th>最终状态</th>
              </tr>
            </thead>
            <tbody>
              {opportunities.map((opp) => {
                const anchor = opp.anchor_zone_id ? formatLevelId(opp.anchor_zone_id) : null;
                const entryText = fixedBand(opp.entry_zone_low, opp.entry_zone_high);
                const worstText = fixed2(opp.worst_acceptable_price);
                return (
                  <tr key={opp.opportunity_id}>
                    <td>
                      <strong>
                        {opp.role_rank === "secondary" ? "备选" : "主选"} · {label(opp.primary_strategy)}
                      </strong>
                      <span className="ledger-sub-mono">{opp.opportunity_id}</span>
                    </td>
                    <td>
                      <span className="ledger-status" data-tone={opp.direction === "long" ? "support" : "pressure"}>
                        {label(opp.direction)}
                      </span>
                      <span className="ledger-sub-mono">
                        {anchor ? `${anchor.title}${anchor.detail ? ` ${anchor.detail}` : ""}` : "—"}
                      </span>
                    </td>
                    <td className="ledger-num">
                      <strong>{entryText}</strong>
                      {worstText !== entryText && <span className="ledger-sub-mono">最差 {worstText}</span>}
                    </td>
                    <td className="ledger-num">{fixed2(opp.stop_price)}</td>
                    <td className="ledger-num">
                      {fixed2(opp.tp1_price)} / {fixed2(opp.tp2_price)}
                    </td>
                    <td className="ledger-num">
                      <strong>{fixed2(opp.planned_rr_at_mid)}R</strong>
                    </td>
                    <td className="ledger-num">
                      {time(opp.confirm_15m_closed_at)} / {time(opp.trigger_5m_closed_at)}
                    </td>
                    <td>
                      <span className="ledger-status" data-tone={lifecycleTone(opp.lifecycle_status)}>
                        {label(opp.lifecycle_status)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );

  return (
    <section className="ledger-sheet" aria-label="XAUUSD 日内复盘与止盈止损账本">
      {/* Row 0: Flat Header & Date Switcher */}
      <header className="ledger-head">
        <div className="ledger-head-left">
          <h1>{mode === "performance" ? "日内止盈止损与模拟绩效" : "日内复盘与批次回放"}</h1>
          <span className="ledger-head-sub">
            按策略日回看已保存的触发、第一止盈平半和移动止损。没有记录的栏位留空。
          </span>
        </div>
        <div className="ledger-controls">
          <button
            type="button"
            className="ledger-btn"
            onClick={() => {
              setUserPickedDay(true);
              setSelectedBatchId(null);
              setSelectedDay((d) => shiftDay(d, -1));
            }}
          >
            前一日
          </button>
          <input
            type="date"
            aria-label="选择复盘策略日"
            className="ledger-date-input"
            value={selectedDay}
            onChange={(e) => {
              if (e.target.value) {
                setUserPickedDay(true);
                setSelectedBatchId(null);
                setSelectedDay(e.target.value);
              }
            }}
          />
          <button
            type="button"
            className="ledger-btn"
            onClick={() => {
              setUserPickedDay(true);
              setSelectedBatchId(null);
              setSelectedDay((d) => shiftDay(d, 1));
            }}
          >
            后一日
          </button>
          <button
            type="button"
            className="ledger-btn"
            onClick={() => {
              setUserPickedDay(false);
              setSelectedBatchId(null);
              setSelectedDay(defaultDay || todayBeijing());
            }}
          >
            今日
          </button>
          <button
            type="button"
            className="ledger-btn"
            onClick={() => void query.refetch()}
          >
            刷新
          </button>
        </div>
      </header>

      {/* Row 1: Five-Column Summary Hairline Strip */}
      <dl className="ledger-summary">
        <div className="ledger-kpi">
          <dt>策略日 / 冻结批次</dt>
          <dd>
            {selectedDay} · {batches.length} 批
          </dd>
        </div>
        <div className="ledger-kpi">
          <dt>冻结候选策略单</dt>
          <dd>
            {opportunities.length} 单
            <small>
              进行中 {pendingCount} · 已触发 {triggeredCount}
            </small>
          </dd>
        </div>
        <div className="ledger-kpi">
          <dt>模拟持仓 / 已平仓</dt>
          <dd>
            {positions.length} / {closedPos.length}
            <small>TP1 触发 {tpHitPos} 笔</small>
          </dd>
        </div>
        <div className="ledger-kpi">
          <dt>止盈止损规则口径</dt>
          <dd>
            TP1 平半 · 15m 移损
            <small>单笔止损 ≤ $20 · RR ≥ 1.50</small>
          </dd>
        </div>
        <div className="ledger-kpi">
          <dt>当日累计实现 R</dt>
          <dd data-tone={totalRealizedR == null ? "neutral" : totalRealizedR >= 0 ? "support" : "pressure"}>
            {totalRealizedR == null ? "—" : `${totalRealizedR >= 0 ? "+" : ""}${totalRealizedR.toFixed(2)}R`}
            <small>{totalRealizedR == null ? "尚无平仓收益记录" : "不含未实现浮盈"}</small>
          </dd>
        </div>
      </dl>

      {query.isError && (
        <p className="intraday-notice intraday-notice--error" role="alert">
          <span>复盘账本读取失败 · {query.error.message}</span>
          <button type="button" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}

      {query.isPending && !dto ? (
        <p className="intraday-status-copy" role="status">
          正在读取 {selectedDay} 日内复盘与止盈止损记录…
        </p>
      ) : batches.length === 0 && opportunities.length === 0 && positions.length === 0 ? (
        <div className="ledger-empty">
          <strong>{selectedDay} 暂无已封存的日内策略记录</strong>
          <p>请使用上方日期切换查看有记录的交易日（例如今日 {defaultDay || todayBeijing()}）。</p>
        </div>
      ) : (
        <div className="ledger-grid">
          {/* Left Main Column: Order by active tab focus */}
          <div className="ledger-col-main">
            {mode === "performance" ? (
              <>
                {positionsSection}
                {opportunitiesSection}
              </>
            ) : (
              <>
                {opportunitiesSection}
                {positionsSection}
              </>
            )}
          </div>

          {/* Right Column: Frozen Batches Timeline + Selected Snapshot Replay */}
          <aside className="ledger-col-side">
            <section className="ledger-section">
              <div className="sheet-section-head">
                <h2>当日封存批次回放</h2>
                <span className="sheet-meta-mono">点击任意批次查看快照</span>
              </div>

              <div className="ledger-table-wrap">
                <table className="ledger-table ledger-batch-table">
                  <thead>
                    <tr>
                      <th>批次 / 时段</th>
                      <th>宏观 · 4H · 1H</th>
                      <th>许可</th>
                      <th>单数</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batches.map((b) => {
                      const isSelected = activeBatch?.batch_id === b.batch_id;
                      const pbCount = b.decision_card?.playbooks?.length ?? 0;
                      return (
                        <tr
                          key={b.batch_id}
                          className={isSelected ? "is-selected" : ""}
                          onClick={() => setSelectedBatchId(b.batch_id)}
                        >
                          <td>
                            <button type="button" className="ledger-batch-select" aria-pressed={isSelected}>
                              #{b.sequence_no} {label(b.slot_code)}
                            </button>
                            <span className="ledger-sub-mono">{time(b.as_of)} CST</span>
                          </td>
                          <td>
                            <span>
                              {label(b.macro_bias)} · {label(b.h4_trend)} · {label(b.h1_regime)}
                            </span>
                          </td>
                          <td>
                            <span className="ledger-status" data-tone={judgmentTone(b.allowed_direction)}>
                              {label(b.allowed_direction)}
                            </span>
                          </td>
                          <td className="ledger-num">
                            <strong>{pbCount}</strong>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            {selectedBatchId && !activeBatch && <p className="ledger-quiet-note">该策略日未找到所选冻结批次。</p>}
            {activeBatch && (
              <section className="ledger-section">
                <div className="sheet-section-head">
                  <h2>
                    快照详情 · #{activeBatch.sequence_no} {label(activeBatch.slot_code)}
                  </h2>
                  <span className="sheet-meta-mono">{time(activeBatch.as_of)} CST</span>
                </div>

                <div className="ledger-snapshot-meta">
                  <div>
                    <span>判决状态</span>
                    <strong>{label(activeBatch.decision_card?.action_now?.state)}</strong>
                  </div>
                  <div>
                    <span>1H 保护位</span>
                    <strong>{value(activeBatch.h1_protection_price ?? activeBatch.decision_card?.current_judgment?.h1_protection_level)}</strong>
                  </div>
                  <div>
                    <span>允许方向</span>
                    <strong>{label(activeBatch.allowed_direction)}</strong>
                  </div>
                </div>

                {activeBatch.decision_card?.current_judgment?.dominant_driver && (
                  <p className="ledger-snapshot-driver">
                    {activeBatch.decision_card.current_judgment.dominant_driver}
                  </p>
                )}

                <IntradayPaPanel key={activeBatch.batch_id} batch={activeBatch}
                  analysis={activeBatch.decision_card.pa_analysis} book={activeBatch.decision_card.playbooks[0]} />
                {activeBatch.decision_card?.playbooks?.length > 0 ? (
                  <div className="ledger-snapshot-books">
                    {activeBatch.decision_card.playbooks.map((pb) => (
                      <div key={pb.opportunity_id} className="ledger-snapshot-book">
                        <div className="ledger-snapshot-book-head">
                          <strong>
                            {pb.role_rank === "secondary" ? "备选" : "主选"} · {label(pb.primary_strategy)} {label(pb.direction)}
                          </strong>
                          <span>{label(pb.lifecycle_status)}</span>
                        </div>
                        <div className="ledger-snapshot-book-nums">
                          <span>入场 {band(pb.execution_numbers?.entry_zone_low, pb.execution_numbers?.entry_zone_high)}</span>
                          <span>止损 {value(pb.execution_numbers?.stop_price)}</span>
                          <span>TP1 {value(pb.execution_numbers?.tp1_price)}</span>
                          <span>RR {value(pb.execution_numbers?.planned_rr_at_mid)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="ledger-quiet-note">
                    该批次无新冻结候选单
                    {activeBatch.decision_card?.what_changed?.previous_settlement?.length
                      ? `；本批结算上批候选 ${activeBatch.decision_card.what_changed.previous_settlement.length} 单（${activeBatch.decision_card.what_changed.previous_settlement.map((s) => label(s.lifecycle_status)).join("、")}）。`
                      : "。"}
                  </p>
                )}
              </section>
            )}
          </aside>
        </div>
      )}
    </section>
  );
}

export function IntradayLedgerReview({
  defaultDay,
  latestBatchId,
  initialBatch,
  mode = "review",
}: {
  defaultDay?: string | null;
  latestBatchId?: string;
  initialBatch?: LedgerBatchSelection;
  mode?: "review" | "performance";
}) {
  const client = useContext(QueryClientContext);
  if (!client) return null;
  return (
    <BoundLedgerReview
      key={initialBatch?.batchId}
      initialBatch={initialBatch}
      defaultDay={defaultDay}
      latestBatchId={latestBatchId ?? "latest"}
      mode={mode}
    />
  );
}
