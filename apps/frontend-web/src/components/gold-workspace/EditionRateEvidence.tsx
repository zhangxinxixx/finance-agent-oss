import { useCallback, useMemo, useState } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import { MarkLineComponent } from "echarts/components";
import type { EChartsOption } from "echarts";
import type { EditionMetric } from "@/adapters/editionEvidence";
import { EChartBox, type EChartPalette } from "@/components/charts/EChartBox";
import { goldSourceLabel, researchTime } from "./goldPresentation";
import "@/styles/edition-rate-evidence.css";

echarts.use([BarChart, LineChart, ScatterChart, MarkLineComponent]);

export type EditionAnchor = "day" | "week";
type LinkState = "joined" | "single" | "orphan" | "undated" | "missing" | "excluded";
type SignatureState = "missing" | "zero" | "value" | "unconverted";
type WindowStatus = "aligned" | "misaligned" | "missing" | "undated" | "no-reference";

interface CurvePoint {
  key: string;
  label: string;
  tenor: string;
  value: number | null;
  date: string | null;
  link: LinkState;
  change: number | null;
  unit: string | null;
}

interface CurveSide {
  canonicalDate: string | null;
  joinedCount: number;
  points: CurvePoint[];
}

interface SignaturePoint {
  key: string;
  label: string;
  state: SignatureState;
  change: number | null;
  bp: number | null;
  unit: string | null;
  date: string | null;
  endDate: string | null;
}

interface WindowPoint {
  key: string;
  label: string;
  unit: string | null;
  source: string | null;
  latestValue: number | null;
  latestDate: string | null;
  anchorValue: number | null;
  anchorDate: string | null;
  change: number | null;
  status: WindowStatus;
}

export interface EditionRateEvidenceModel {
  anchor: EditionAnchor;
  anchorLabel: string;
  asOfLabel: string;
  reference: { start: string; end: string } | null;
  latest: CurveSide;
  anchorCurve: CurveSide;
  signature: SignaturePoint[];
  response: WindowPoint[];
}

const ANCHORS: ReadonlyArray<{ id: EditionAnchor; label: string }> = [
  { id: "day", label: "上一观测" },
  { id: "week", label: "周锚点" },
];

const NOMINAL: ReadonlyArray<{ key: string; tenor: string; label: string }> = [
  { key: "US03M", tenor: "3M", label: "3M" },
  { key: "US02Y", tenor: "2Y", label: "2Y" },
  { key: "US05Y", tenor: "5Y", label: "5Y" },
  { key: "US10Y", tenor: "10Y", label: "10Y" },
  { key: "US30Y", tenor: "30Y", label: "30Y" },
];

const SIGNATURE: ReadonlyArray<{ key: string; label: string; tone: "blue" | "emerald" | "gold" }> = [
  { key: "US10Y", label: "名义10Y", tone: "blue" },
  { key: "REAL10Y", label: "实际10Y", tone: "emerald" },
  { key: "BREAKEVEN_10Y", label: "通胀补偿", tone: "gold" },
];

const RESPONSE: ReadonlyArray<{ key: string; label: string }> = [
  { key: "XAUUSD_DAILY", label: "XAUUSD" },
  { key: "DXY", label: "美元指数" },
];

const LINK_TEXT: Record<LinkState, string> = {
  joined: "同日连线",
  single: "同日单点",
  orphan: "异日点",
  undated: "有值无日期",
  missing: "缺失",
  excluded: "单位不同，未画入",
};

const isPercent = (unit: string | null | undefined): boolean => unit?.trim() === "%";

const anchorLabelOf = (anchor: EditionAnchor): string => anchor === "day" ? "上一观测" : "周锚点";

const magnitude = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 5 });
const formatMagnitude = (value: number) => magnitude.format(value);

function formatSignedMagnitude(value: number): string {
  if (value === 0) return formatMagnitude(0);
  return value > 0 ? `+${formatMagnitude(value)}` : formatMagnitude(value);
}

function toBp(change: number): number {
  return change * 100;
}

function formatBp(change: number): string {
  const bp = toBp(change);
  return bp.toLocaleString("zh-CN", { signDisplay: "exceptZero", maximumSignificantDigits: 5 }) + " bp";
}

function formatLevel(value: number | null, unit: string | null): string {
  if (value === null) return "缺失";
  const suffix = unit ? ` ${unit === "index" ? "点" : unit}` : "";
  return `${formatMagnitude(value)}${suffix}`;
}

function formatStoredChange(change: number | null, unit: string | null): string {
  if (change === null) return "缺失";
  if (isPercent(unit)) {
    return formatBp(change);
  }
  const suffix = unit ? ` ${unit === "index" ? "点" : unit}` : "";
  return `${formatSignedMagnitude(change)}${suffix}`;
}

function canonicalDate(points: ReadonlyArray<{ value: number | null; date: string | null }>): string | null {
  const counts = new Map<string, number>();
  for (const point of points) {
    if (point.value === null || point.date === null) continue;
    counts.set(point.date, (counts.get(point.date) ?? 0) + 1);
  }
  let best: string | null = null;
  let bestCount = 0;
  for (const [date, count] of counts) {
    if (count > bestCount || (count === bestCount && (best === null || date > best))) {
      best = date;
      bestCount = count;
    }
  }
  return best;
}

function linkFor(value: number | null, date: string | null, unit: string | null, canonical: string | null, joinedCount: number): LinkState {
  if (!isPercent(unit)) return value === null ? "missing" : "excluded";
  if (value === null) return "missing";
  if (date === null) return "undated";
  if (canonical === null || date !== canonical) return "orphan";
  return joinedCount >= 2 ? "joined" : "single";
}

function curveSide(metrics: Map<string, EditionMetric>, anchor: EditionAnchor, field: "latest" | "anchor"): CurveSide {
  const draft = NOMINAL.map(item => {
    const metric = metrics.get(item.key);
    const slot = field === "latest" ? null : metric?.[anchor];
    return {
      key: item.key,
      label: metric?.label ?? item.label,
      tenor: item.tenor,
      value: (field === "latest" ? metric?.value : slot?.value) ?? null,
      date: (field === "latest" ? metric?.endDate : slot?.date) ?? null,
      change: slot?.change ?? null,
      unit: metric?.unit ?? null,
    };
  });
  const plottable = draft.map(point => isPercent(point.unit)
    ? { value: point.value, date: point.date }
    : { value: null, date: null });
  const canonical = canonicalDate(plottable);
  const joinedCount = canonical === null ? 0 : plottable.filter(point => point.value !== null && point.date === canonical).length;
  return {
    canonicalDate: canonical,
    joinedCount,
    points: draft.map(point => ({ ...point, link: linkFor(point.value, point.date, point.unit, canonical, joinedCount) })),
  };
}

function signaturePoints(metrics: Map<string, EditionMetric>, anchor: EditionAnchor): SignaturePoint[] {
  return SIGNATURE.map(item => {
    const metric = metrics.get(item.key);
    const slot = metric?.[anchor];
    const unit = metric?.unit ?? null;
    const change = slot?.change ?? null;
    const date = slot?.date ?? null;
    const state: SignatureState = change === null ? "missing" : !isPercent(unit) ? "unconverted" : change === 0 ? "zero" : "value";
    return { key: item.key, label: item.label, state, change, bp: isPercent(unit) && change !== null ? toBp(change) : null,
      unit, date, endDate: metric?.endDate ?? null };
  });
}

function windowPoints(metrics: Map<string, EditionMetric>, anchor: EditionAnchor, reference: EditionRateEvidenceModel["reference"]): WindowPoint[] {
  return RESPONSE.map(item => {
    const metric = metrics.get(item.key);
    const slot = metric?.[anchor];
    const unit = metric?.unit ?? null;
    const latestValue = metric?.value ?? null;
    const latestDate = metric?.endDate ?? null;
    const anchorValue = slot?.value ?? null;
    const anchorDate = slot?.date ?? null;
    const change = slot?.change ?? null;
    let status: WindowStatus;
    if (anchorValue === null || latestValue === null || change === null) status = "missing";
    else if (!anchorDate || !latestDate) status = "undated";
    else if (!reference) status = "no-reference";
    else if (anchorDate === reference.start && latestDate === reference.end) status = "aligned";
    else status = "misaligned";
    return {
      key: item.key,
      label: metric?.label ?? item.label,
      unit,
      source: metric?.source ?? null,
      latestValue,
      latestDate,
      anchorValue,
      anchorDate,
      change,
      status,
    };
  });
}

/** Group each side by its own stored dates. A line may include only one date. */
export function buildEditionRateEvidenceModel(metrics: readonly EditionMetric[], anchor: EditionAnchor, asOf: string): EditionRateEvidenceModel {
  const indexed = new Map(metrics.map(metric => [metric.key, metric]));
  const latest = curveSide(indexed, anchor, "latest");
  const anchorCurve = curveSide(indexed, anchor, "anchor");
  const nominal = indexed.get("US10Y");
  const start = nominal?.[anchor]?.date;
  const reference = nominal?.endDate && start && isPercent(nominal.unit) && nominal.value !== null
    ? { start, end: nominal.endDate } : null;
  return {
    anchor,
    anchorLabel: anchorLabelOf(anchor),
    asOfLabel: researchTime(asOf),
    reference,
    latest,
    anchorCurve,
    signature: signaturePoints(indexed, anchor),
    response: windowPoints(indexed, anchor, reference),
  };
}

interface DotPayload {
  value: number;
  key: string;
  date: string | null;
  link: LinkState;
  symbolSize: number;
  symbol: string;
  itemStyle: { color: string; borderColor: string; borderWidth: number };
}

function pointStyle(link: LinkState, selected: boolean, fill: string, edge: string, surface: string, ink: string): { symbolSize: number; color: string; borderColor: string; borderWidth: number } {
  const open = link === "orphan" || link === "undated";
  return {
    symbolSize: selected ? 14 : 8,
    color: open ? surface : fill,
    borderColor: selected ? ink : edge,
    borderWidth: selected || open ? 2 : 0,
  };
}

function curveSeries(side: CurveSide, name: string, fill: string, edge: string, palette: EChartPalette, selectedKey: string | null, shape: "circle" | "diamond") {
  const lineData: Array<DotPayload | null> = side.points.map(point => {
    if (point.link !== "joined" || point.value === null) return null;
    const style = pointStyle(point.link, point.key === selectedKey, fill, edge, palette.surface, palette.ink1);
    return {
      value: point.value,
      key: point.key,
      date: point.date,
      link: point.link,
      symbol: shape,
      symbolSize: style.symbolSize,
      itemStyle: { color: style.color, borderColor: style.borderColor, borderWidth: style.borderWidth },
    };
  });
  const loose = side.points.flatMap(point => {
    if ((point.link !== "orphan" && point.link !== "undated" && point.link !== "single") || point.value === null) return [];
    const style = pointStyle(point.link, point.key === selectedKey, fill, edge, palette.surface, palette.ink1);
    return [{
      value: [point.tenor, point.value] as [string, number],
      key: point.key,
      date: point.date,
      link: point.link,
      symbol: point.link === "undated" ? "triangle" : shape === "diamond" ? "diamond" : "circle",
      symbolSize: style.symbolSize,
      itemStyle: { color: style.color, borderColor: style.borderColor, borderWidth: style.borderWidth },
    }];
  });
  const series: Array<Record<string, unknown>> = [];
  if (side.joinedCount >= 2) {
    series.push({
      name: `${name} · 同日连线`,
      type: "line",
      data: lineData,
      connectNulls: false,
      showSymbol: true,
      symbol: shape,
      z: 3,
      lineStyle: { width: 2, color: fill },
      itemStyle: { color: fill },
    });
  }
  if (loose.length) {
    series.push({
      name: `${name} · 未并线`,
      type: "scatter",
      data: loose,
      z: 4,
    });
  }
  return series;
}

function plottedValues(side: CurveSide): number[] {
  return side.points.flatMap(point => point.link === "missing" || point.link === "excluded" || point.value === null ? [] : [point.value]);
}

function chartFont(): string {
  if (typeof window === "undefined") return "IBM Plex Sans SC, PingFang SC, sans-serif";
  return getComputedStyle(document.documentElement).getPropertyValue("--font-sans").trim() || "IBM Plex Sans SC, PingFang SC, sans-serif";
}

function tooltipText(params: unknown): string {
  const row = (Array.isArray(params) ? params[0] : params) as { data?: DotPayload | { value?: [string, number] | number; key?: string; date?: string | null; link?: LinkState }; seriesName?: string; name?: string };
  const data = row?.data;
  if (!data || typeof data !== "object") return "";
  const value = Array.isArray(data.value) ? data.value[1] : data.value;
  if (typeof value !== "number") return "";
  const date = data.date ?? "日期未提供";
  const link = data.link ? LINK_TEXT[data.link] : "";
  return [row.name || data.key, row.seriesName, `${formatMagnitude(value)}%`, date, link].filter(Boolean).join("\n");
}

export function editionRateCurveOption(model: EditionRateEvidenceModel, palette: EChartPalette, selectedKey: string | null): EChartsOption | null {
  const values = [...plottedValues(model.latest), ...plottedValues(model.anchorCurve)];
  if (!values.length) return null;
  const font = chartFont();
  return {
    animation: false,
    backgroundColor: "transparent",
    textStyle: { fontFamily: font, color: palette.ink3 },
    legend: { show: false },
    grid: { left: 8, right: 12, top: 18, bottom: 4, containLabel: true },
    tooltip: {
      renderMode: "richText",
      trigger: "item",
      confine: true,
      backgroundColor: palette.surface,
      borderColor: palette.inkMuted,
      textStyle: { color: palette.ink1, fontSize: 12, fontFamily: font },
      formatter: tooltipText,
    },
    xAxis: {
      type: "category",
      data: NOMINAL.map(item => item.tenor),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: palette.inkMuted } },
      axisLabel: { color: palette.ink1, fontSize: 12, fontFamily: font, margin: 10 },
    },
    yAxis: {
      type: "value",
      scale: true,
      axisLabel: { color: palette.ink3, fontSize: 11, fontFamily: font, formatter: (value: number) => formatMagnitude(value) },
      splitLine: { lineStyle: { color: palette.grid } },
    },
    series: [
      ...curveSeries(model.latest, "最新原值", palette.gold, palette.gold, palette, selectedKey, "circle"),
      ...curveSeries(model.anchorCurve, model.anchorLabel, palette.blue, palette.blue, palette, selectedKey, "diamond"),
    ] as EChartsOption["series"],
  };
}

function inRateWindow(model: EditionRateEvidenceModel, point: SignaturePoint) {
  return model.reference !== null && point.date === model.reference.start && point.endDate === model.reference.end;
}

export function editionRateSignatureOption(model: EditionRateEvidenceModel, palette: EChartPalette, selectedKey: string | null): EChartsOption | null {
  const present = model.signature.filter(point => point.bp !== null && inRateWindow(model, point));
  if (!present.length) return null;
  const font = chartFont();
  const toneColor = { blue: palette.blue, emerald: palette.emerald, gold: palette.gold };
  const bars = model.signature.map(point => {
    const tone = SIGNATURE.find(item => item.key === point.key)?.tone ?? "blue";
    if (!inRateWindow(model, point) || point.state !== "value" || point.bp === null) return { value: null as number | null, key: point.key };
    return {
      value: point.bp,
      key: point.key,
      itemStyle: {
        color: toneColor[tone],
        borderColor: point.key === selectedKey ? palette.ink1 : toneColor[tone],
        borderWidth: point.key === selectedKey ? 2 : 0,
        borderRadius: point.bp >= 0 ? [3, 3, 0, 0] : [0, 0, 3, 3],
      },
    };
  });
  const zeros = model.signature.flatMap(point => {
    if (!inRateWindow(model, point) || point.state !== "zero") return [];
    const tone = SIGNATURE.find(item => item.key === point.key)?.tone ?? "blue";
    return [{
      value: [point.label, 0] as [string, number],
      key: point.key,
      symbol: "circle",
      symbolSize: point.key === selectedKey ? 12 : 8,
      itemStyle: { color: palette.surface, borderColor: point.key === selectedKey ? palette.ink1 : toneColor[tone], borderWidth: 2 },
    }];
  });
  return {
    animation: false,
    backgroundColor: "transparent",
    textStyle: { fontFamily: font, color: palette.ink3 },
    legend: { show: false },
    grid: { left: 8, right: 10, top: 16, bottom: 4, containLabel: true },
    tooltip: {
      renderMode: "richText",
      trigger: "item",
      confine: true,
      backgroundColor: palette.surface,
      borderColor: palette.inkMuted,
      textStyle: { color: palette.ink1, fontSize: 12, fontFamily: font },
      formatter: (params: unknown) => {
        const row = (Array.isArray(params) ? params[0] : params) as { data?: { key?: string; value?: number | [string, number] }; name?: string };
        const key = row.data?.key;
        const point = model.signature.find(item => item.key === key);
        if (!point) return "";
        return `${point.label}\n${formatStoredChange(point.change, point.unit)}`;
      },
    },
    xAxis: {
      type: "category",
      data: model.signature.map(point => point.label),
      axisTick: { show: false },
      axisLine: { onZero: false, lineStyle: { color: palette.inkMuted } },
      axisLabel: {
        color: palette.ink1,
        fontSize: 11,
        fontFamily: font,
        interval: 0,
        formatter: (label: string) => {
          const point = model.signature.find(item => item.label === label);
          if (point?.state === "missing") return `${label}\n缺失`;
          if (point?.state === "unconverted") return `${label}\n未换算`;
          if (point && !inRateWindow(model, point)) return `${label}\n窗口不同`;
          return label;
        },
      },
    },
    yAxis: {
      type: "value",
      splitNumber: 4,
      nameTextStyle: { color: palette.ink3, fontSize: 11, fontFamily: font },
      axisLabel: { color: palette.ink3, fontSize: 11, fontFamily: font },
      splitLine: { lineStyle: { color: palette.grid } },
    },
    series: [
      {
        name: "已存变化",
        type: "bar",
        barWidth: 22,
        data: bars,
        markLine: {
          silent: true,
          symbol: "none",
          label: { show: false },
          lineStyle: { color: palette.inkMuted, width: 1, type: "solid" },
          data: [{ yAxis: 0 }],
        },
      },
      ...(zeros.length ? [{ name: "已存零", type: "scatter" as const, data: zeros, z: 4 }] : []),
    ],
  };
}

function sideNotes(side: CurveSide): string {
  const notes = side.points.flatMap(point => {
    if (point.link === "orphan") return [`${point.tenor} 日期 ${point.date}，只画点`];
    if (point.link === "undated") return [`${point.tenor} 有原值但日期未提供，只画点`];
    if (point.link === "excluded") return [`${point.tenor} 单位不是%，未画入`];
    if (point.link === "missing") return [`${point.tenor} 缺失`];
    return [];
  });
  return notes.length ? `${notes.join("，")}。` : "";
}

function sideSentence(title: string, side: CurveSide): string {
  const notes = sideNotes(side);
  if (!side.points.some(point => point.link !== "missing" && point.link !== "excluded")) {
    return notes ? `${title}${notes}` : `${title}没有可绘制的百分比原值。`;
  }
  if (side.canonicalDate && side.joinedCount >= 2) return `${title}在 ${side.canonicalDate} 连接 ${side.joinedCount} 个期限。${notes}`;
  if (side.canonicalDate) return `${title}在 ${side.canonicalDate} 只有一个期限，只画点。${notes}`;
  return `${title}有原值，但没有可用日期，只画点。${notes}`;
}

function CurveTable({ model }: { model: EditionRateEvidenceModel }) {
  return <table className="ere-table">
    <caption className="ere-sr">同一观察日的收益率以实线连接，其他日期保留独立点。</caption>
    <thead><tr><th>期限</th><th>本期</th><th>本期日期</th><th>{model.anchorLabel}</th><th>比较日期</th><th>变化</th></tr></thead>
    <tbody>{model.latest.points.map((latest, i) => {
      const base = model.anchorCurve.points[i];
      return <tr key={latest.key} data-key={latest.key} data-latest-link={latest.link} data-anchor-link={base.link}>
        <th scope="row">{latest.tenor}</th><td>{formatLevel(latest.value, latest.unit)}</td><td>{latest.date ?? "缺失"}</td>
        <td>{formatLevel(base.value, base.unit)}</td><td>{base.date ?? "缺失"}</td><td>{formatStoredChange(base.change, base.unit)}</td>
      </tr>;
    })}</tbody>
  </table>;
}

const windowLabels: Record<WindowStatus, string> = {
  missing: "缺少可比较的端点", undated: "观察日期不足", aligned: "与利率窗口一致",
  misaligned: "与利率窗口不同", "no-reference": "美债比较窗口不足",
};

export function EditionRateEvidence({ metrics, asOf }: { metrics: EditionMetric[]; asOf: string }) {
  const [anchor, setAnchor] = useState<EditionAnchor>("day");
  const [selectedKey, setSelectedKey] = useState("US10Y");
  const model = useMemo(() => buildEditionRateEvidenceModel(metrics, anchor, asOf), [metrics, anchor, asOf]);
  const selected = metrics.find(metric => metric.key === selectedKey) ?? metrics[0];
  const activeKey = selected?.key ?? null;
  const curveOption = useCallback((palette: EChartPalette) => editionRateCurveOption(model, palette, activeKey) ?? {}, [model, activeKey]);
  const signatureOption = useCallback((palette: EChartPalette) => editionRateSignatureOption(model, palette, activeKey) ?? {}, [model, activeKey]);
  const curveReady = plottedValues(model.latest).length + plottedValues(model.anchorCurve).length > 0;
  const signatureReady = model.signature.some(point => point.bp !== null && inRateWindow(model, point));
  const reference = model.reference;
  const curveNotes = [sideNotes(model.latest), sideNotes(model.anchorCurve)].filter(Boolean);

  return <section className="ere" aria-label="报告利率与黄金证据" data-anchor={anchor} data-selected={activeKey ?? ""}>
    <div className="ere-stage">
      <article className="ere-panel" aria-label="美债期限结构">
        <header className="ere-panel-head"><h3>美债收益率曲线 <small>（%）</small></h3>
          <div className="ere-anchor analysis-segment" role="radiogroup" aria-label="比较锚点" onKeyDown={event => {
            if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key)) return;
            event.preventDefault();
            const next = event.key === "Home" ? "day" : event.key === "End" ? "week" : anchor === "day" ? "week" : "day";
            setAnchor(next);
            event.currentTarget.querySelector<HTMLButtonElement>(`button[value="${next}"]`)?.focus();
          }}>
            {ANCHORS.map(item => <button key={item.id} type="button" value={item.id} role="radio" aria-checked={anchor === item.id}
              tabIndex={anchor === item.id ? 0 : -1} onClick={() => setAnchor(item.id)}>{item.label}</button>)}
          </div>
        </header>
        <ul className="ere-legend" aria-label="期限结构图例">
          <li><i aria-hidden="true" />本期 <b data-canonical="latest">{model.latest.canonicalDate ?? "日期缺失"}</b></li>
          <li><i aria-hidden="true" />{model.anchorLabel} <b data-canonical="anchor">{model.anchorCurve.canonicalDate ?? "日期缺失"}</b></li>
        </ul>
        {curveReady ? <div aria-hidden="true"><EChartBox option={curveOption} height={215} /></div> : <p className="ere-empty">本版没有可绘制的名义收益率。</p>}
        {curveNotes.length > 0 && <p className="ere-note">{sideSentence("本期", model.latest)}{sideSentence(model.anchorLabel, model.anchorCurve)}</p>}
        <details className="ere-table-wrap"><summary>逐期限核对收益率和日期</summary><div><CurveTable model={model} /></div></details>
      </article>
      <article className="ere-panel" aria-label="名义10Y、实际10Y与通胀补偿">
        <header className="ere-panel-head"><h3>10 年期利率变动</h3><span>{reference ? reference.start + " → " + reference.end : "国债比较端点不足"}</span></header>
        <ul className="ere-signature" aria-label="10 年期利率原值变化">{model.signature.map(point => <li key={point.key}
          data-signature-key={point.key} data-state={point.state} data-bp={point.bp ?? ""}>
          <span>{point.label}</span><strong>{formatStoredChange(point.change, point.unit)}</strong>
          {point.change !== null && !inRateWindow(model, point) && <small>{point.date} → {point.endDate}</small>}
        </li>)}</ul>
        {signatureReady ? <div aria-hidden="true"><EChartBox option={signatureOption} height={182} /></div>
          : <p className="ere-empty">缺少与 10 年期美债窗口一致的变动值。</p>}
        {model.signature.some(point => point.change !== null && !inRateWindow(model, point)) &&
          <p className="ere-note">独立窗口的读数已标出起止日期。图内各项使用相同的两端日期。</p>}
      </article>
    </div>
    <article className="ere-panel" aria-label="同窗口黄金与美元">
      <header className="ere-panel-head"><h3>黄金和美元有同期价格变化吗？</h3></header>
      <div className="ere-response">{model.response.map(point => <section key={point.key} data-response-key={point.key} data-window={point.status}>
        <header><h4>{point.label}</h4><span>{windowLabels[point.status]}</span></header>
        <p className="ere-price">{formatLevel(point.latestValue, point.unit)} <time>{point.latestDate}</time></p>
        {point.anchorValue !== null ? <p>{model.anchorLabel} {point.anchorDate} · {formatLevel(point.anchorValue, point.unit)} · 变化 {formatStoredChange(point.change, point.unit)}</p> :
          <p>本版未留存{model.anchorLabel}的完整价格对照。</p>}
        <small>{point.source ? goldSourceLabel(point.source) : "来源未提供"}</small>
      </section>)}</div>
    </article>
    <details className="ere-audit">
      <summary>核对各指标原值、来源和观察日期</summary>
      <label>选择指标 <select value={activeKey ?? ""} onChange={e => setSelectedKey(e.target.value)}>
        {metrics.map(metric => <option value={metric.key} key={metric.key}>{metric.label}</option>)}
      </select></label>
      {selected && <div className="ere-table-wrap"><table className="ere-table">
        <caption>{selected.key} · {selected.source ?? "来源未提供"} · 报告截止 {model.asOfLabel}</caption>
        <thead><tr><th>观察端点</th><th>日期</th><th>原值</th><th>至本期变化</th></tr></thead>
        <tbody><tr><th>本期</th><td>{selected.endDate ?? "缺失"}</td><td>{formatLevel(selected.value, selected.unit)}</td><td>—</td></tr>
          {ANCHORS.map(({ id, label }) => <tr key={id}><th scope="row">{label}</th><td>{selected[id]?.date ?? "缺失"}</td>
            <td>{formatLevel(selected[id]?.value ?? null, selected.unit)}</td><td>{formatStoredChange(selected[id]?.change ?? null, selected.unit)}</td></tr>)}</tbody>
      </table></div>}
    </details>
  </section>;
}
