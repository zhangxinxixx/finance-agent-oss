import { lazy, Suspense, useState } from "react";
import type { BatchSlot, IntradayPaAnalysis, IntradayPaFrame, Playbook } from "@/types/intraday-plan";
import { time, value } from "./intradayPlanLabels";

const CandleChart = lazy(() => import("./IntradayPaChart"));
const frameNames = { "1w": "周线", "1d": "日线", "4h": "4小时", "1h": "1小时", "15m": "15分", "5m": "5分" };

export function IntradayPaPanel({ analysis, batch, book }: {
  analysis?: IntradayPaAnalysis | null;
  batch: BatchSlot;
  book?: Playbook;
}) {
  const [selected, setSelected] = useState<IntradayPaFrame["timeframe"]>("15m");
  const matches = analysis?.schema_version === "intraday_plan.pa.v1" && analysis.batch_id === batch.batch_id
    && Date.parse(analysis.as_of) === Date.parse(batch.as_of);
  const frames = matches ? analysis.timeframes : [];
  const frame = frames.find((f) => f.timeframe === selected) ?? frames[0];
  const candle = frame?.candles[frame.candles.length - 1];
  const confirmation = book && frame?.confirmations.find((c) => c.opportunity_id === book.opportunity_id);
  return <section className="sheet-side-section intraday-pa" aria-label="多周期价格行为">
    <div className="sheet-section-head">
      <h2>多周期价格行为</h2><small className="sheet-meta-mono">批次截止 {time(batch.as_of)} 北京时间</small>
    </div>
    {frame ? <>
      <div className="intraday-pa-frames" role="group" aria-label="图表周期">
        {frames.map((item) => <button type="button" key={item.timeframe}
          aria-pressed={item === frame} onClick={() => setSelected(item.timeframe)}>{frameNames[item.timeframe]}</button>)}
      </div>
      <div className="intraday-pa-read">
        <strong>{frame.judgment || "本周期判断缺失"}</strong>
        {candle && <span className="fa-price-num">收盘 {value(candle.close)}</span>}
      </div>
      {candle && <Suspense fallback={<p role="status">正在绘制已收盘 K 线…</p>}>
        <CandleChart frame={frame} book={book} />
      </Suspense>}
      {frame.missing_reason && <p className="intraday-pa-missing">{frame.missing_reason}</p>}
      {confirmation && <p className="intraday-pa-confirm">
        {frame.timeframe === "5m" ? "5 分钟触发" : "15 分钟确认"} · {
          confirmation.state === "confirmed" ? "已确认" : confirmation.state === "waiting" ? "等待" : "已结束"
        }{confirmation.closed_at && <> · {time(confirmation.closed_at)}</>}
      </p>}
      {frame.evidence.length > 0 && <ul className="intraday-pa-evidence">
        {frame.evidence.filter((line) => !candle || !line.startsWith("最近一根开盘 ")).map((line) => <li key={line}>{line}</li>)}
      </ul>}
      <small className="intraday-pa-source">
        {frame.source || "行情来源未记录"}{frame.last_close_at && <> · 最近收盘 {time(frame.last_close_at)}</>}
        {frame.bar_count != null && <> · {frame.bar_count} 根</>}
      </small>
    </> : <p className="intraday-pa-missing">该批次缺少可核验的价格行为记录。</p>}
  </section>;
}
