import { useState, type ReactNode } from "react";
import { type useIntradayPlan, useIntradayPlanDay } from "@/hooks/useIntradayPlan";
import type { IntradayPlanLatestResponse } from "@/types/intraday-plan";
import { IntradayDecisionCard } from "./IntradayDecisionCard";
import { IntradayOptionMapDrawer } from "./IntradayOptionMapDrawer";
import { IntradaySessionTimeline } from "./IntradaySessionTimeline";
import { label, time } from "./intradayPlanLabels";

function PlanDay({
  latest,
  batch,
  day,
  stale,
  onReview,
  extraDrawer,
}: {
  latest: IntradayPlanLatestResponse;
  batch: NonNullable<IntradayPlanLatestResponse["current_batch"]>;
  day: string;
  stale: boolean;
  onReview?: (day: string, batchId: string) => void;
  extraDrawer?: ReactNode;
}) {
  const [selectedId, select] = useState<string | null>(null);
  const selected = selectedId ?? batch.batch_id;
  const historical = selected !== batch.batch_id;
  const archive = useIntradayPlanDay(historical ? day : null, batch.batch_id);
  const frozen = archive.data?.batches.find((b) => b.batch_id === selected);
  const snapshot = historical
    ? frozen
    : { ...batch, decision_card: latest.decision_card, option_price_map: latest.option_price_map };

  const hasCard = Boolean(
    snapshot?.decision_card?.action_now?.state && Array.isArray(snapshot.decision_card.playbooks),
  );

  return (
    <>
      <div className="intraday-dossier">
        <IntradaySessionTimeline
          day={day}
          timeline={batch.day_timeline}
          current={batch.batch_id}
          selected={selected}
          onSelect={(id) => select(id === batch.batch_id ? null : id)}
        >
          {historical && (
            <div className="intraday-history-note" role="status">
              <span className="intraday-banner-copy">历史封存 · 仅供复盘</span>
              <button type="button" onClick={() => select(null)}>
                返回当前批次
              </button>
            </div>
          )}

          {!historical && latest.status === "partial" && (
            <p className="intraday-notice" role="status">
              部分数据可用 · {label(latest.reason_code)}
            </p>
          )}

          {historical && archive.isError && (
            <p className="intraday-notice intraday-notice--error" role="alert">
              <span>封存批次读取失败 · {archive.error.message}</span>
              <button type="button" onClick={() => void archive.refetch()}>
                重试
              </button>
            </p>
          )}

          {hasCard && snapshot ? (
            <IntradayDecisionCard
              key={selected}
              batch={snapshot}
              card={snapshot.decision_card}
              historical={historical}
              stale={!historical && stale}
              quote={historical ? undefined : latest.live_quote_projection}
              cost={historical ? undefined : latest.cost_assumption.estimated_cost_usd_per_oz}
              activeLevels={snapshot.option_price_map?.level_interactions?.active_levels}
              onReview={onReview && (() => onReview(day, snapshot.batch_id))}
            />
          ) : (
            historical &&
            !archive.isError && (
              <p className="intraday-status-copy" role="status">
                {archive.isPending ? "正在读取封存批次…" : "所选封存批次暂缺"}
              </p>
            )
          )}
        </IntradaySessionTimeline>
      </div>

      {((hasCard && snapshot) || extraDrawer) && (
        <div className="intraday-drawers-row">
          {hasCard && snapshot && <IntradayOptionMapDrawer map={snapshot.option_price_map} />}
          {extraDrawer}
        </div>
      )}
    </>
  );
}

export function IntradayPlanWorkspace({
  latest,
  onReview,
  extraDrawer,
}: {
  latest: ReturnType<typeof useIntradayPlan>;
  onReview?: (day: string, batchId: string) => void;
  extraDrawer?: ReactNode;
}) {
  const dto = latest.data;
  const hasPlanDay = Boolean(dto && dto.status !== "empty" && dto.current_batch && dto.strategy_day);
  return (
    <section className="intraday-workspace" aria-label="XAUUSD 日内计划">
      {latest.isError && (
        <p className="intraday-notice intraday-notice--error" role="alert">
          <span className="intraday-banner-copy">
            日内计划刷新失败 · {latest.error.message}
            {dto && <> · 上次读取 {time(dto.data_quality.checked_at)} CST，仅供复盘</>}
          </span>
          <button type="button" onClick={() => void latest.refetch()}>
            重试
          </button>
        </p>
      )}

      {latest.isPending && (
        <div className="intraday-loading" role="status">
          正在读取日内计划…
        </div>
      )}

      {dto?.status === "empty" ? (
        <div className="intraday-empty">
          <h1>暂无 XAUUSD 日内计划</h1>
          <p>尚无已封存批次。可展开下方策略研究与结构分析，或前往行情监控与报告中心查阅当日数据。</p>
        </div>
      ) : (
        dto?.current_batch &&
        dto.strategy_day && (
          <PlanDay
            key={dto.strategy_day}
            latest={dto}
            batch={dto.current_batch}
            day={dto.strategy_day}
            stale={latest.isError}
            onReview={onReview}
            extraDrawer={extraDrawer}
          />
        )
      )}

      {!hasPlanDay && extraDrawer ? <div className="intraday-drawers-row">{extraDrawer}</div> : null}
    </section>
  );
}
