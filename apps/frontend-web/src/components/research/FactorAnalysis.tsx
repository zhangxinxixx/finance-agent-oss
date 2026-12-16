import { useMemo } from "react";
import { ChevronRight } from "lucide-react";
import { useReadingChoice } from "@/components/shared/ReadingSurface";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import { FinancialDataTable, type FinancialColumnDef } from "@/components/tables/FinancialDataTable";
import { ImpactBadge, StatusPill, type GoldImpactTone } from "@/components/ui/primitives";
import type { GoldFact, GoldFactStatus, GoldImpact, GoldWorkspace } from "@/types/gold-workspace";
import { comparableMetric, factorChanges, metricDelta, metricReading } from "./MetricHistory";
import { CORE_FACTORS, FactorEvidence } from "./FactorEvidence";
import { priceText } from "@/components/market-monitor/format";
import "./FactorAnalysis.css";

type FilterKey = "all" | "support" | "pressure" | "mixed" | "neutral" | "unconfirmed" | "stale" | "missing" | "unverified";
type Bucket = Exclude<FilterKey, "all">;

const STATUS_LABEL: Record<GoldFactStatus, string> = {
  fresh: "新鲜",
  recent: "近期",
  stale: "陈旧",
  unavailable: "缺失",
  unverified: "未核验",
};

const STATUS_TONE: Record<GoldFactStatus, "good" | "info" | "warn" | "bad" | "neutral"> = {
  fresh: "good",
  recent: "info",
  stale: "warn",
  unavailable: "bad",
  unverified: "neutral",
};

const IMPACT_LABEL: Record<GoldImpact, string> = {
  supportive: "偏多支撑",
  pressure: "偏空承压",
  mixed: "信号分歧",
  neutral: "中性",
  unconfirmed: "待确认",
};

const FILTERS: Array<{ key: FilterKey; label: string }> = [
  { key: "all", label: "全部" },
  { key: "support", label: "偏多支撑" },
  { key: "pressure", label: "偏空承压" },
  { key: "mixed", label: "信号分歧" },
  { key: "neutral", label: "中性" },
  { key: "unconfirmed", label: "待确认" },
  { key: "stale", label: "陈旧" },
  { key: "missing", label: "缺失" },
  { key: "unverified", label: "未核验" },
];

export function mapGoldImpactTone(impact: GoldImpact | string | null | undefined): GoldImpactTone {
  if (impact === "supportive") return "support";
  if (impact === "pressure") return "pressure";
  if (impact === "mixed") return "mixed";
  return "unknown";
}

function isCurrent(status: GoldFactStatus): boolean {
  return status === "fresh" || status === "recent";
}

/** Stale, missing and unverified stay in their own bucket and are not a current direction. */
function factorBucket(fact: GoldFact): Bucket {
  if (fact.status === "stale") return "stale";
  if (fact.status === "unavailable") return "missing";
  if (!isCurrent(fact.status)) return "unverified";
  if (fact.impact === "supportive") return "support";
  if (fact.impact === "pressure") return "pressure";
  if (fact.impact === "mixed") return "mixed";
  if (fact.impact === "neutral") return "neutral";
  return "unconfirmed";
}

function finite(value: number | null | undefined): value is number {
  return value != null && Number.isFinite(value);
}

function factorName(fact: GoldFact): string {
  const label = fact.key === "US10Y" ? "美国 10Y 名义收益率"
    : fact.key === "XAUUSD" ? "黄金现货 XAUUSD" : fact.label;
  if (fact.key === "COT_GOLD_NET" && !label.includes("仅期货")) return `${label}（仅期货）`;
  return label;
}

function readingText(value: number | null, unit: string): string {
  if (!finite(value)) return "无值";
  return metricReading(value, unit);
}

function comparisonParts(fact: GoldFact): { date: string | null; value: string | null; note: string | null; empty: boolean } {
  const hasValue = finite(fact.comparison_value);
  const hasDate = Boolean(fact.comparison_date);
  const undatedPrevious = fact.comparison_basis === "provider_previous_session" && !fact.comparison_date;
  if (!hasValue && !hasDate && !undatedPrevious) return { date: null, value: null, note: null, empty: true };
  return {
    date: fact.comparison_date ?? (undatedPrevious ? null : "日期未提供"),
    value: hasValue ? metricReading(fact.comparison_value, fact.unit) : "比较值未提供",
    note: undatedPrevious ? "前收日未提供" : null,
    empty: false,
  };
}

function addedLimit(fact: GoldFact, basis: string): string | null {
  if (!isCurrent(fact.status)) return null;
  const short = fact.short_term_summary.trim();
  if (!short || basis.includes(short)) return null;
  const extras = short.split("；").slice(1).map((part) => part.trim()).filter((part) => part && !basis.includes(part.replace(/。$/, "")));
  return extras.length ? extras.join("；") : null;
}

function transmission(fact: GoldFact): { basis: string; limit: string | null; macro: string | null } {
  const basis = fact.interpretation.trim();
  const macroRaw = fact.macro_effect.basis !== "unavailable" ? fact.macro_effect.summary.trim() : "";
  const macro = macroRaw && macroRaw !== basis && !basis.includes(macroRaw) ? macroRaw : null;
  const limit = addedLimit(fact, basis);
  if (!basis && !macro && !limit) return { basis: fact.short_term_summary.trim(), limit: null, macro: null };
  return { basis, limit, macro };
}

function directionLabel(fact: GoldFact): string {
  return isCurrent(fact.status) ? IMPACT_LABEL[fact.impact] : STATUS_LABEL[fact.status];
}

interface FactorRow extends GoldFact {
  core: boolean;
  metric?: MarketMonitorMetric;
  changes: ReturnType<typeof factorChanges>;
  condition?: GoldWorkspace["environment_watch"]["conditions"][number];
}

function changeText(row: FactorRow, period: number) {
  const delta = row.changes[period];
  return delta ? metricDelta(delta.value, delta.unit) : "—";
}

function searchText(fact: FactorRow): string {
  const comparison = comparisonParts(fact);
  const text = transmission(fact);
  return [
    factorName(fact),
    fact.key,
    fact.source,
    goldSourceLabel(fact.source),
    readingText(fact.value, fact.unit),
    ...fact.changes.map((_, i) => changeText(fact, i)),
    fact.condition?.supportive_condition,
    fact.condition?.pressure_condition,
    researchTime(fact.observed_at),
    comparison.date,
    comparison.value,
    comparison.note,
    directionLabel(fact),
    isCurrent(fact.status) ? STATUS_LABEL[fact.status] : null,
    text.basis,
    text.limit,
    text.macro,
  ].filter(Boolean).join(" ");
}

function factorColumns(expanded: string | null, onToggle: (key: string | null) => void): FinancialColumnDef<FactorRow>[] {
  const changes = ["日变动", "周变动", "月变动"].map<FinancialColumnDef<FactorRow>>((header, period) => ({
    id: ["day", "week", "month"][period],
    header,
    accessorFn: item => item.changes[period]?.value,
    sortUndefined: "last",
    enableGlobalFilter: false,
    cell: ({ row }) => {
      const item = row.original;
      const change = item.changes[period];
      return <span className={change ? "v338-num" : "factor-matrix__missing"}>{changeText(item, period)}</span>;
    },
  }));
  return [
    {
      id: "label",
      header: "因子与来源",
      accessorFn: searchText,
      sortFn: (a, b) => factorName(a.original).localeCompare(factorName(b.original), "zh-CN"),
      cell: ({ row }) => {
        const item = row.original;
        const open = expanded === item.key;
        return <button className="factor-matrix__identity" type="button" aria-expanded={open}
          data-factor={item.key} data-core={item.core} onClick={() => onToggle(open ? null : item.key)}>
          <ChevronRight size={14} aria-hidden="true" />
          <span><strong className="factor-matrix__name">{factorName(item)}</strong>
            <span className="factor-matrix__meta">{goldSourceLabel(item.source)} · {item.key}</span>
          </span>
        </button>;
      },
    },
    {
      id: "reading",
      header: "最新读数",
      accessorFn: item => item.value ?? undefined,
      sortDescFirst: false,
      sortUndefined: "last",
      enableGlobalFilter: false,
      cell: ({ row }) => {
        const item = row.original;
        const missing = !finite(item.value);
        return <>
          <strong className={missing ? "factor-matrix__level is-missing" : "factor-matrix__level v338-num"}
            data-reading={missing ? "missing" : item.value === 0 ? "zero" : "value"}>
            {item.key === "XAUUSD" && !missing ? priceText(item.value) + " USD/oz" : readingText(item.value, item.unit)}
          </strong>
          <time className="factor-matrix__time v338-num" dateTime={item.observed_at ?? undefined}>
            {item.observed_at ? researchTime(item.observed_at) : "无观测时间"}
          </time>
        </>;
      },
    },
    {
      id: "comparison",
      header: "比较期",
      accessorFn: (row) => row.comparison_date || undefined,
      enableGlobalFilter: false,
      sortUndefined: "last",
      cell: ({ row }) => {
        const parts = comparisonParts(row.original);
        if (parts.empty) return <span className="factor-matrix__missing">未提供</span>;
        return (
          <div className="factor-matrix__compare">
            {parts.date && <span className="v338-num factor-matrix__time">{parts.date}</span>}
            {parts.value && <span className="v338-num factor-matrix__delta">{parts.value}</span>}
            {parts.note && <span className="factor-matrix__note">{parts.note}</span>}
          </div>
        );
      },
    },
    ...changes,
    {
      id: "impact",
      header: "对黄金",
      accessorFn: (row) => directionLabel(row),
      enableGlobalFilter: false,
      sortFn: (a, b) => directionLabel(a.original).localeCompare(directionLabel(b.original), "zh-CN"),
      cell: ({ row }) => {
        const item = row.original;
        if (!isCurrent(item.status)) {
          return <StatusPill tone={STATUS_TONE[item.status]}>{STATUS_LABEL[item.status]}</StatusPill>;
        }
        return (
          <div className="factor-matrix__direction">
            <ImpactBadge tone={mapGoldImpactTone(item.impact)} label={IMPACT_LABEL[item.impact]} />
            <span className="factor-matrix__freshness">{STATUS_LABEL[item.status]}</span>
          </div>
        );
      },
    },
    {
      id: "interpretation",
      header: "传导与限制",
      accessorFn: (row) => {
        const text = transmission(row);
        return [text.basis, text.limit, text.macro].filter(Boolean).join(" ");
      },
      enableGlobalFilter: false,
      cell: ({ row }) => {
        const text = transmission(row.original);
        return (
          <div className="factor-matrix__body">
            {text.basis && <p>{text.basis}</p>}
            {text.limit && <p>{text.limit}</p>}
          </div>
        );
      },
    },
    {
      id: "conditions",
      header: "转多 / 转空观察阈值",
      enableSorting: false,
      cell: ({ row }) => {
        const condition = row.original.condition;
        return condition ? <div className="factor-matrix__conditions">
          <span data-condition="supportive_condition"><b>转多</b>{condition.supportive_condition}</span>
          <span data-condition="pressure_condition"><b>转空</b>{condition.pressure_condition}</span>
        </div> : <span className="factor-matrix__missing">—</span>;
      },
    },
  ];
}

interface FactorProps {
  factors: GoldFact[];
  price?: GoldFact;
  watch?: GoldWorkspace["environment_watch"];
  metrics?: MarketMonitorMetric[];
  report?: GoldWorkspace["research"] | null;
  editionId?: string | null;
}

export function FactorAnalysis({ factors, price, watch, metrics, report, editionId }: FactorProps) {
  const [filter, setFilter] = useReadingChoice<FilterKey>("factor-filter", "all");
  const [detail, setDetail] = useReadingChoice<string | null>("factor-detail", null);
  const [onlyConditions, setOnlyConditions] = useReadingChoice("factor-conditions", false);
  const rows = useMemo(() => {
    const byKey = new Map(factors.map(item => [item.key, item]));
    if (price) byKey.set(price.key, price);
    const conditions = new Map(watch?.conditions.map(item => [item.key, item]));
    const order = new Set([...CORE_FACTORS, ...byKey.keys()]);
    return Array.from(order).flatMap(key => {
      const fact = byKey.get(key);
      if (!fact) return [];
      const metric = comparableMetric(fact, metrics ?? []);
      return [{ ...fact, core: CORE_FACTORS.includes(key), metric, changes: factorChanges(fact, metric), condition: conditions.get(key) }];
    });
  }, [factors, price, watch, metrics]);
  const core = rows.filter(row => row.core);
  const count = (key: FilterKey, items: FactorRow[]) => key === "all" ? items.length : items.filter(item => factorBucket(item) === key).length;
  const missingCore = CORE_FACTORS.length - core.length + count("missing", core) + count("unverified", core);
  const hasConditions = rows.some(row => row.condition);
  const filtered = useMemo(() => rows.filter(row =>
    (filter === "all" || factorBucket(row) === filter) && (!hasConditions || !onlyConditions || row.condition)
  ), [filter, rows, onlyConditions, hasConditions]);
  return (
    <section className="v338-panel factor-matrix" aria-label="全因子证据矩阵">
      <div className="factor-matrix__heading">
        <h2>核心十维</h2>
        <span>核心行 {core.length}/{CORE_FACTORS.length}</span>
        <span>边际支撑 {count("support", core)}</span>
        <span>偏空压制 {count("pressure", core)}</span>
        <span>分歧 {count("mixed", core)}</span>
        {count("neutral", core) > 0 && <span>中性 {count("neutral", core)}</span>}
        {count("unconfirmed", core) > 0 && <span>待确认 {count("unconfirmed", core)}</span>}
        <span>陈旧 {count("stale", core)}</span>
        {missingCore > 0 && <span>缺失或未核验 {missingCore}</span>}
      </div>
      <p className="factor-matrix__legend">含黄金现货，补充指标 {rows.length - core.length} 项单列。变动按指标自身方向，横线表示数据不可比或未设条件。点击因子查依据。</p>
      <FinancialDataTable
        toolbar={<div className="factor-matrix__toolbar">
          <div className="v338-seg factor-matrix__filters" role="group" aria-label="因子筛选">
            {FILTERS.map(btn => <button key={btn.key} type="button" aria-pressed={filter === btn.key}
              className={filter === btn.key ? "active" : ""} onClick={() => setFilter(btn.key)}>
              {btn.label} ({count(btn.key, rows)})
            </button>)}
          </div>
          {hasConditions && <label className="factor-matrix__filter">
            <input type="checkbox" checked={onlyConditions} onChange={event => setOnlyConditions(event.target.checked)} />
            只看有阈值的因子
          </label>}
        </div>}
        data={filtered}
        columns={factorColumns(detail, setDetail)}
        searchPlaceholder="搜索因子名称、来源或解释…"
        pageSize={20}
        emptyTitle="当前筛选条件无匹配因子"
        rowDetail={row => detail === row.key && <FactorEvidence fact={row} metric={row.metric} report={report} editionId={editionId} />}
      />
      {hasConditions && watch?.note && <p className="factor-matrix__legend">{watch.note}</p>}
    </section>
  );
}
