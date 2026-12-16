import { useState } from "react";
import type { ActiveLevelInteraction, AdsNumber, Playbook } from "@/types/intraday-plan";
import { formatLevelId, label, sourceLabel, time, value } from "./intradayPlanLabels";

interface LevelRow {
  id: string;
  title: string;
  timeTag: string | null;
  timeframe: string;
  price: number;
  role: "resistance" | "support" | "protection";
  initialRoleText: string;
  stateText: string;
  touchCount: number | null;
  planBadge: string | null;
}

type TfFilter = "ALL" | "1H" | "4H" | "1D";

function toFinite(input?: AdsNumber): number | null {
  if (input == null || input === "") return null;
  const num = Number(input);
  return Number.isFinite(num) ? num : null;
}

/**
 * Clean Swiss-grid XAUUSD structural levels table.
 * Zero decorative dots or progress bars — pure tabular precision with playbook anchor tags.
 */
export function IntradaySpotLevelRail({
  spotPrice,
  spotTime,
  spotSource,
  protectionPrice,
  activeLevels,
  playbooks,
}: {
  spotPrice?: AdsNumber;
  spotTime?: string | null;
  spotSource?: string | null;
  protectionPrice?: AdsNumber;
  activeLevels?: ActiveLevelInteraction[];
  playbooks?: Playbook[];
}) {
  const [showAll, setShowAll] = useState(false);
  const [tfFilter, setTfFilter] = useState<TfFilter>("ALL");

  const spot = toFinite(spotPrice);
  const protection = toFinite(protectionPrice);

  const planByAnchor = new Map<string, string>();
  const planByPrice: Array<{ price: number; tag: string }> = [];
  for (const pb of playbooks ?? []) {
    const tag = pb.role_rank === "secondary" ? "备选入场" : "主选入场";
    if (pb.anchor_zone_id) planByAnchor.set(pb.anchor_zone_id, tag);
    const p = toFinite(pb.execution_numbers?.entry_zone_low);
    if (p != null) planByPrice.push({ price: p, tag });
  }

  const parsedLevels: LevelRow[] = (activeLevels ?? [])
    .map((item): LevelRow | null => {
      const low = toFinite(item.zone_low);
      const high = toFinite(item.zone_high);
      const mid = low != null && high != null ? (low + high) / 2 : low ?? high;
      if (mid == null) return null;
      const meta = formatLevelId(item.level_id);
      const role: "resistance" | "support" =
        spot != null
          ? mid >= spot
            ? "resistance"
            : "support"
          : item.initial_role === "resistance"
            ? "resistance"
            : "support";
      const planBadge =
        planByAnchor.get(item.level_id) ??
        planByPrice.find((entry) => Math.abs(entry.price - mid) < 0.05)?.tag ??
        null;
      return {
        id: item.level_id,
        title: meta.title,
        timeTag: meta.detail,
        timeframe: meta.timeframe,
        price: mid,
        role,
        initialRoleText: item.initial_role ? label(item.initial_role) : "—",
        stateText: label(item.state),
        touchCount: typeof item.touch_count === "number" ? item.touch_count : null,
        planBadge,
      };
    })
    .filter((item): item is LevelRow => item !== null);

  if (spot == null || (parsedLevels.length === 0 && protection == null)) return null;

  const filtered =
    tfFilter === "ALL"
      ? parsedLevels
      : parsedLevels.filter((item) => item.timeframe === tfFilter);

  const aboveAll = filtered
    .filter((item) => item.price >= spot)
    .sort((a, b) => a.price - b.price);
  const belowAll = filtered
    .filter((item) => item.price < spot)
    .sort((a, b) => b.price - a.price);

  // Deduplicate identical price rows in collapsed view so trader sees distinct price shelves
  const pickDistinct = (rows: LevelRow[], limit: number) => {
    if (showAll) return rows;
    const picked: LevelRow[] = [];
    const seen = new Set<string>();
    for (const r of rows) {
      const key = r.price.toFixed(2);
      if (seen.has(key)) continue;
      seen.add(key);
      picked.push(r);
      if (picked.length >= limit) break;
    }
    return picked;
  };

  const aboveRows = pickDistinct(aboveAll, 4).slice().reverse();
  const belowBase = pickDistinct(belowAll, 4);

  const protectionAlreadyShown =
    protection != null &&
    [...aboveRows, ...belowBase].some((item) => Math.abs(item.price - protection) < 0.5);

  const protectionRow: LevelRow | null =
    protection != null && !protectionAlreadyShown && (tfFilter === "ALL" || tfFilter === "1H")
      ? {
          id: "h1-protection",
          title: "1H 暂停保护位",
          timeTag: "结构底线",
          timeframe: "1H",
          price: protection,
          role: "protection",
          initialRoleText: "保护位",
          stateText: "1H 保护",
          touchCount: null,
          planBadge: null,
        }
      : null;

  const aboveFinal = [
    ...aboveRows,
    ...(protectionRow && protectionRow.price >= spot ? [protectionRow] : []),
  ].sort((a, b) => b.price - a.price);

  const belowFinal = [
    ...belowBase,
    ...(protectionRow && protectionRow.price < spot ? [protectionRow] : []),
  ].sort((a, b) => b.price - a.price);

  const shownCount = aboveFinal.length + belowFinal.length;
  const totalCount = filtered.length + (protectionRow ? 1 : 0);

  const has1H = parsedLevels.some((r) => r.timeframe === "1H");
  const has4H = parsedLevels.some((r) => r.timeframe === "4H");
  const has1D = parsedLevels.some((r) => r.timeframe === "1D");

  const renderRow = (row: LevelRow) => {
    const delta = row.price - spot;
    const deltaPct = spot > 0 ? (delta / spot) * 100 : 0;
    const sign = delta >= 0 ? "+" : "";
    return (
      <tr key={row.id} className={`sheet-ladder-row is-${row.role}${row.planBadge ? " is-anchored" : ""}`}>
        <td>
          <span className="sheet-ladder-name">
            <strong>{row.title}</strong>
            {row.timeTag && <span className="sheet-ladder-time">{row.timeTag}</span>}
            {row.planBadge && <span className="sheet-ladder-tag">{row.planBadge}</span>}
          </span>
        </td>
        <td className="sheet-ladder-muted">{row.initialRoleText}</td>
        <td className="sheet-ladder-state">
          {row.stateText}
          {row.touchCount != null && row.touchCount > 0 ? ` · ${row.touchCount}×` : ""}
        </td>
        <td className="sheet-ladder-num sheet-ladder-price">{value(row.price)}</td>
        <td className="sheet-ladder-num">
          <span className="sheet-ladder-delta" data-sign={delta >= 0 ? "pos" : "neg"}>
            {sign}{delta.toFixed(2)}
            <small> ({sign}{deltaPct.toFixed(2)}%)</small>
          </span>
        </td>
      </tr>
    );
  };

  return (
    <div className="sheet-ladder" aria-label="XAUUSD 关键结构位表">
      <div className="sheet-ladder-head">
        <div className="sheet-ladder-title">
          <h3>活跃结构价位</h3>
          <span className="sheet-meta-mono">
            阻力 {aboveAll.length} · 支撑 {belowAll.length}
          </span>
        </div>

        <div className="sheet-ladder-controls">
          <div className="sheet-tf-tabs" role="group" aria-label="按周期筛选结构位">
            {(
              [
                ["ALL", "全部"],
                ...(has1H ? [["1H", "1H"]] : []),
                ...(has4H ? [["4H", "4H"]] : []),
                ...(has1D ? [["1D", "日线"]] : []),
              ] as Array<[TfFilter, string]>
            ).map(([code, text]) => (
              <button
                key={code}
                type="button"
                className={tfFilter === code ? "is-active" : ""}
                onClick={() => setTfFilter(code)}
              >
                {text}
              </button>
            ))}
          </div>
          {totalCount > shownCount || showAll ? (
            <button
              type="button"
              className="sheet-text-btn"
              onClick={() => setShowAll((v) => !v)}
            >
              {showAll ? "仅看邻近" : `全部 (${totalCount})`}
            </button>
          ) : null}
        </div>
      </div>

      <div className="sheet-ladder-scroll">
        <table className="sheet-ladder-table">
          <thead>
            <tr>
              <th>结构位</th>
              <th>原角色</th>
              <th>状态</th>
              <th>价位 (USD)</th>
              <th>距现价</th>
            </tr>
          </thead>
          <tbody>
            {aboveFinal.map(renderRow)}
            <tr className="sheet-ladder-spot">
              <td colSpan={3}>
                <span className="sheet-spot-inline">
                  <strong>SPOT 闭合现货</strong>
                  <span>
                    {time(spotTime)} CST{spotSource ? ` · ${sourceLabel(spotSource)}` : ""}
                  </span>
                </span>
              </td>
              <td className="sheet-ladder-num sheet-spot-num">{value(spot)}</td>
              <td className="sheet-ladder-num sheet-ladder-muted">当前基准</td>
            </tr>
            {belowFinal.map(renderRow)}
          </tbody>
        </table>
      </div>
    </div>
  );
}
