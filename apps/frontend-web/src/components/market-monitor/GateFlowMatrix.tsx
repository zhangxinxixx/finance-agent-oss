import { useMemo, useState, type CSSProperties, type KeyboardEvent } from "react";
import type { GateFlowPoint } from "@/hooks/useGateFlow";
import "./GateFlowMatrix.css";

const rows = [
  ["top_long_change", "大户多仓增减", "张"],
  ["top_short_change", "大户空仓增减", "张"],
  ["oi_change", "总持仓增减", "张"],
  ["buy", "主动买入", "张"],
  ["sell", "主动卖出", "张"],
  ["delta", "成交净差 Δ", "张"],
  ["cvd", "累计差 CVD", "张"],
  ["long_users_change", "持多人数增减", "人"],
  ["short_users_change", "持空人数增减", "人"],
  ["long_liq", "多头强平", "张"],
  ["short_liq", "空头强平", "张"],
] as const;
type Field = typeof rows[number][0];
const clock = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const decimal = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const signed = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4, signDisplay: "exceptZero" });
const isSigned = (field: Field) => field.endsWith("_change") || field === "delta" || field === "cvd";
const valueText = (key: Field, value: number | null) => value == null ? "—" : (isSigned(key) ? signed : decimal).format(value);

function tone(key: Field, value: number | null) {
  if (value == null) return "missing";
  if (value === 0) return "zero";
  if (key === "long_liq" || key === "short_liq") return "liq";
  return key === "sell" || value < 0 ? "negative" : "positive";
}

export function GateFlowMatrix({ points, activeIndex, onPreview, onPin }: {
  points: GateFlowPoint[];
  activeIndex: number;
  onPreview: (i: number | null) => void;
  onPin: (i: number) => void;
}) {
  const [focus, setFocus] = useState({ row: 0, time: points[points.length - 1]?.time });
  const times = useMemo(() => points.map(point => clock.format(point.time * 1000)), [points]);
  const current = points.findIndex(point => point.time === focus.time);
  const tabIndex = current < 0 ? points.length - 1 : current;
  const cells = useMemo(() => rows.map(([field, label, unit], row) => {
    const max = Math.max(...points.map(p => p[field] == null ? 0 : Math.abs(p[field])));
    return points.map((point, col) => {
      const value = point[field];
      const title = times[col] + " · " + label + " " + (value == null ? "缺测" : valueText(field, value) + " " + unit);
      return <button key={point.time} role="gridcell" type="button" className="gate-block"
        aria-label={title} title={title} data-tone={tone(field, value)} data-cell={row + "-" + col}
        tabIndex={focus.row === row && tabIndex === col ? 0 : -1}
        style={value && max ? { "--gate-intensity": (16 + 84 * Math.sqrt(Math.abs(value) / max)).toFixed(1) + "%" } as CSSProperties : undefined}
        onPointerEnter={() => onPreview(col)}
        onFocus={() => { setFocus({ row, time: point.time }); onPin(col); }}
        onClick={() => onPin(col)} />;
    });
  }), [focus.row, tabIndex, onPin, onPreview, points, times]);

  function move(event: KeyboardEvent<HTMLDivElement>) {
    const position = (event.target as HTMLElement).dataset.cell;
    if (!position) return;
    let [row, col] = position.split("-").map(Number);
    switch (event.key) {
      case "ArrowLeft": col--; break;
      case "ArrowRight": col++; break;
      case "ArrowDown": row++; break;
      case "ArrowUp": row--; break;
      case "Home": col = 0; break;
      case "End": col = points.length - 1; break;
      default: return;
    }
    event.preventDefault();
    event.currentTarget.querySelector<HTMLButtonElement>(`[data-cell="${row}-${col}"]`)?.focus();
  }
  if (!points.length) return null;
  const tickHours = points.length > 48 ? 3 : points.length > 24 ? 2 : 1;
  return <div className="gate-matrix" style={{ "--gate-count": points.length } as CSSProperties}>
    <div role="grid" aria-label="每 15 分钟合约订单流热图" className="gate-grid" onKeyDown={move}
      onPointerLeave={() => onPreview(null)}>
      {rows.map(([field, label, unit], row) => <div role="row" className="gate-row" key={field}>
        <span role="rowheader">{label}</span>
        <div role="presentation" className="gate-strip">{cells[row]}</div>
        <output aria-live="off" title={label + "（" + unit + "）"}>{valueText(field, points[activeIndex][field])}</output>
      </div>)}
      <div aria-hidden="true" className="gate-guide">
        <i style={{ left: 100 * activeIndex / points.length + "%" }} />
      </div>
    </div>
    <div className="gate-row gate-ticks" aria-hidden="true">
      <span>北京时间</span>
      <div className="gate-timeline">{times.map((label, i) => {
        const hour = Number(label.slice(0, 2));
        if (!label.endsWith(":00") || hour % tickHours) return null;
        return <span key={points[i].time} style={{ left: i * 100 / points.length + "%" }}>{label}</span>;
      })}</div>
      <span>张 / 人</span>
    </div>
  </div>;
}
