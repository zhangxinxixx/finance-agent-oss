import { useId, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import { priceText } from "@/components/market-monitor/format";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import type { GoldFact } from "@/types/gold-workspace";
import "./MarketSpotLadder.css";

type DailyBar = { date: string; open: number; high: number; low: number; close: number };
type MarkKey = "high" | "open" | "close" | "spot" | "low";
type Mark = { key: MarkKey; price: number };

const ORDER: MarkKey[] = ["high", "open", "close", "spot", "low"];
const NAME: Record<MarkKey, string> = { high: "日高", open: "开盘", close: "收盘", spot: "现货", low: "日低" };
const TAG: Record<MarkKey, string> = { high: "HIGH", open: "OPEN", close: "CLOSE", spot: "SPOT", low: "LOW" };

/** Layout only: how wide a label is on the ~450px column. Not a market distance. */
function labelPercent(name: string): number {
  return Math.min(46, Math.max(84, Array.from(name).length * 13) / 400 * 100);
}

function labelEdge(pct: number, width: number): "start" | "mid" | "end" {
  if (pct <= width / 2) return "start";
  if (pct >= 100 - width / 2) return "end";
  return "mid";
}

function positive(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

function utcDay(date: unknown): string | null {
  if (typeof date !== "string") return null;
  return /^(\d{4}-\d{2}-\d{2})(?:$|T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$)/.exec(date.trim())?.[1] ?? null;
}

function readyBar(bar: DailyBar | null): DailyBar | "missing" | "invalid" {
  if (!bar) return "missing";
  const date = utcDay(bar.date);
  if (!date || !positive(bar.open) || !positive(bar.high) || !positive(bar.low) || !positive(bar.close)) return "invalid";
  if (bar.high < bar.low || bar.open > bar.high || bar.open < bar.low || bar.close > bar.high || bar.close < bar.low) return "invalid";
  return { date, open: bar.open, high: bar.high, low: bar.low, close: bar.close };
}

function spotPrice(price: GoldFact): number | "missing" | "invalid" {
  if (price.value == null || price.status === "unavailable") return "missing";
  return positive(price.value) ? price.value : "invalid";
}

function quality(price: GoldFact): string[] {
  const notes: string[] = [];
  if (price.market_open === false) notes.push("休市");
  if (price.status === "stale") notes.push("陈旧");
  if (price.status === "unverified") notes.push("未核");
  return notes;
}

function byOrder(a: MarkKey, b: MarkKey): number {
  return ORDER.indexOf(a) - ORDER.indexOf(b);
}

function groupsOf(marks: Mark[], low: number, high: number) {
  const span = high - low;
  const groups: { price: number; pct: number; marks: Mark[] }[] = [];
  for (const mark of [...marks].sort((a, b) => a.price - b.price || byOrder(a.key, b.key))) {
    const last = groups[groups.length - 1];
    if (last && last.price === mark.price) last.marks.push(mark);
    else groups.push({ price: mark.price, pct: (mark.price - low) / span * 100, marks: [mark] });
  }
  return groups;
}

function pinsFit(groups: { pct: number; name: string }[]): boolean {
  const boxes = groups.map(group => {
    const width = labelPercent(group.name);
    const edge = labelEdge(group.pct, width);
    const start = edge === "start" ? group.pct : edge === "end" ? group.pct - width : group.pct - width / 2;
    return [start, start + width] as const;
  }).sort((a, b) => a[0] - b[0]);
  return boxes.every((box, index) => index === 0 || box[0] >= boxes[index - 1][1] + 1.5);
}

function names(marks: Mark[]): string {
  return marks.map(mark => NAME[mark.key]).join(" · ");
}

/** XAUUSD spot beside the latest supplied UTC daily bar. Positions are coordinates of those prices only. */
export function MarketSpotLadder({ price, bar, editionId, children }: {
  price: GoldFact;
  bar: DailyBar | null;
  editionId: string | null;
  children?: ReactNode;
}) {
  const titleId = useId();
  const daily = readyBar(bar);
  const spot = spotPrice(price);
  const ready = typeof daily === "string" ? null : daily;
  const spotValue = typeof spot === "number" ? spot : null;
  const outside = spotValue != null && ready != null && (spotValue < ready.low || spotValue > ready.high);
  const ranged = ready != null && ready.high > ready.low;
  const placed = ready && ranged ? groupsOf([
    { key: "low", price: ready.low }, { key: "high", price: ready.high },
    { key: "open", price: ready.open }, { key: "close", price: ready.close },
    ...(!outside && spotValue != null ? [{ key: "spot" as const, price: spotValue }] : []),
  ], ready.low, ready.high) : [];
  const layout = !ranged ? "closed" : pinsFit(placed.map(group => ({ pct: group.pct, name: names(group.marks) }))) ? "pins" : "flow";
  const notes = quality(price);
  if (outside) notes.push("越界");
  const ladder = [
    ...ready ? (["high", "open", "close", "low"] as const).map(key => ({ key, price: ready[key] })) : [],
    ...spotValue != null ? [{ key: "spot" as const, price: spotValue }] : [],
  ].sort((a, b) => b.price - a.price || byOrder(a.key, b.key));
  const levelsLink = editionId ? reportEditionLink("/dashboard/analysis#gold-levels", editionId) : null;

  return (
    <article className="v338-panel v338-hero-ladder-panel" aria-labelledby={titleId}>
      <div className="v338-panel-head">
        <div className="v338-panel-title">
          <h2 id={titleId}>不对称空间尺与关键结构梯</h2>
        </div>
        <Link className="v338-text-link" to="/strategy">执行条件 <ArrowRight size={13} aria-hidden="true" /></Link>
      </div>
      <section aria-label="XAUUSD 空间尺" data-layout={layout}>
        <p className="spot-ladder-note">XAUUSD · USD/oz · 现货刻度不含 GC 期货价位</p>
        {daily === "missing" && <p role="status" className="spot-ladder-note" data-state="attention">日线暂缺，空间尺未展开。</p>}
        {daily === "invalid" && <p role="status" className="spot-ladder-note" data-state="attention">日线读数异常，未展开空间尺。</p>}
        {ready && <p className="spot-ladder-note">{ready.date} UTC 日线为最新可用，不表示前一交易日。</p>}
        {ready && !ranged && <p role="status" className="spot-ladder-note">日高与日低相同，空间尺不展开。</p>}
        {ranged && <div className="spot-ladder-scale">
          <div className="spot-ladder-track" aria-hidden="true">
            <svg viewBox="0 0 100 12" preserveAspectRatio="none" focusable="false">
              {placed.map(group => group.marks.some(mark => mark.key === "spot") ? null : (
                <line key={group.price} data-level="tick" x1={group.pct} x2={group.pct} y1="0" y2="12" />
              ))}
            </svg>
            {placed.filter(group => group.marks.some(mark => mark.key === "spot")).map(group => (
              <span key="spot" className="spot-ladder-spot" style={{ left: `${group.pct}%` }} />
            ))}
          </div>
          <ul className={layout === "pins" ? "spot-ladder-pins" : "spot-ladder-values"} aria-label="空间尺读数，从低到高">
            {placed.map(group => (
              <li key={group.price} className={group.marks.some(mark => mark.key === "spot") ? "is-spot" : undefined}
                data-edge={labelEdge(group.pct, labelPercent(names(group.marks)))} style={layout === "pins" ? { left: `${group.pct}%` } : undefined}>
                <span>{names(group.marks)}</span>
                <b className="v338-num">{priceText(group.price)}</b>
              </li>
            ))}
          </ul>
        </div>}
        {outside && <p role="status" className="spot-ladder-note" data-state="attention">
          {ready && ready.high === ready.low ? "现货越界：不在该日线高低点上。" : "现货越界：不在该日线高低区间内。"}
        </p>}
        {typeof spot === "string" && <p role="status" className="spot-ladder-note" data-state="attention">
          {spot === "invalid" ? "现货读数异常" : "现货观测缺失"}{notes.length ? ` · ${notes.join(" · ")}` : ""}。
        </p>}
      </section>
      {ladder.length > 0 && <div className="v338-structure-ladder" role="list">
        {ladder.map(mark => {
          const day = ready ? `${ready.date.slice(5)} UTC ` : "";
          const flagged = mark.key === "spot" && notes.length > 0;
          return (
            <div key={mark.key} role="listitem" className={mark.key === "spot" ? "v338-structure-rung is-spot" : "v338-structure-rung"}>
              <div className="v338-rung-axis"><span className="v338-level-tag">{TAG[mark.key]}</span></div>
              <div className="v338-rung-info">
                <strong>{mark.key === "spot" ? `${flagged ? "现货参考" : "当前现货观测"} · XAUUSD` : `${day}${NAME[mark.key]}`}</strong>
                {mark.key === "spot" && <p>
                  {researchTime(price.observed_at).replace(/:00 北京时间$/, " 北京时间")} · {goldSourceLabel(price.source)}
                </p>}
              </div>
              <div className="v338-rung-price">
                <strong className="v338-num">{priceText(mark.price)}</strong>
                {flagged && <small className="spot-ladder-flag">{notes.join(" · ")}</small>}
              </div>
            </div>
          );
        })}
      </div>}
      {children}
      <div className="v338-source-chip-row">
        <Link className="v338-source-chip" to="/cme-options">CME 期权墙位 <ArrowRight size={12} aria-hidden="true" /></Link>
        {levelsLink && <Link className="v338-source-chip" to={levelsLink}>本版关键位 <ArrowRight size={12} aria-hidden="true" /></Link>}
        <Link className="v338-source-chip" to="/market-monitor?chart=candlestick#market-cross-asset">行情详情 <ArrowRight size={12} aria-hidden="true" /></Link>
      </div>
    </article>
  );
}
