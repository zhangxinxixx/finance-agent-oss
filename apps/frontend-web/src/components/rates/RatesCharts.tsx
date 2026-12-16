import { lazy, Suspense, type ReactNode } from "react";
import { goldSourceLabel } from "@/components/gold-workspace/goldPresentation";
import { datedValues, type Indicators } from "./ratesModel";

const Chart = lazy(() => import("@/components/charts/EChartBox").then((m) => ({ default: m.EChartBox })));
export interface Marks {
  name: string;
  data: (number | null)[];
  color: "blue" | "gold" | "purple" | "emerald";
  dashed?: boolean;
  points?: boolean;
}
export function Panel({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <article className="analysis-panel rates-section">
      <header>
        <h3>{title}</h3>
        {note && <small>{note}</small>}
      </header>
      {children}
    </article>
  );
}
export function RatePlot({
  names,
  marks,
  label,
  unit,
  bars = false,
  height = 200,
}: {
  names: string[];
  marks: Marks[];
  label: string;
  unit: string;
  bars?: boolean | "signed";
  height?: number;
}) {
  if (!marks.some((s) => s.data.some((v) => v !== null)))
    return (
      <p className="rates-plot-empty" role="status">
        此窗口没有可绘制的{label}原值。
      </p>
    );
  return (
    <figure className="rates-display-plot" aria-label={label}>
      <figcaption>
        {bars === "signed" ? <>
          <span>{marks[0]?.name}</span>
          <span><i style={{ background: "var(--chart-blue)" }} />上升</span>
          <span><i style={{ background: "var(--chart-rose)" }} />下降</span>
        </> : marks.map((s) => (
          <span key={s.name}>
            <i style={{ background: `var(--chart-${s.color})` }} />
            {s.name}
          </span>
        ))}
        <small>{unit}</small>
      </figcaption>
      <Suspense fallback={<p>正在载入图表…</p>}>
        <Chart
          height={height}
          option={(p) => ({
            animation: false,
            grid: { left: 52, right: 20, top: 14, bottom: 30 },
            tooltip: { trigger: "axis", renderMode: "richText", confine: true },
            xAxis: {
              type: "category",
              data: names,
              axisTick: { show: false },
              axisLabel: { color: p.ink3, hideOverlap: true },
              axisLine: { onZero: false, lineStyle: { color: p.grid } },
            },
            yAxis: {
              type: "value",
              scale: !bars,
              splitNumber: 3,
              axisLabel: { color: p.ink3 },
              splitLine: { lineStyle: { color: p.grid } },
            },
            series: marks.map((line) => ({
              type: bars ? "bar" : "line",
              name: line.name,
              data: bars === "signed" ? line.data.map(value => value === null ? null : {
                value, itemStyle: { color: value < 0 ? p.rose : value > 0 ? p.blue : p.slate },
              }) : line.data,
              barMinHeight: bars === "signed" ? 1 : 0,
              barMaxWidth: 30,
              connectNulls: false,
              showSymbol: true,
              symbolSize: 6,
              itemStyle: { color: p[line.color] },
              lineStyle: {
                color: p[line.color],
                width: line.points ? 0 : 2,
                type: line.dashed ? "dashed" : "solid",
              },
            })),
          })}
        />
      </Suspense>
    </figure>
  );
}
export function EndpointsPlot({
  ms,
  series,
  unit,
  label,
  end,
}: {
  ms: Indicators;
  series: [key: string, label: string][];
  unit: string;
  label: string;
  end?: string;
}) {
  const units: Record<string, Record<string, number>> = {
    "%": { "%": 1 },
    bp: { "%": 100, bp: 1 },
    十亿美元: { B: 1 },
    指数点: { index: 1 },
  };
  const points = series.map(([key]) => {
    const m = ms[key],
      scale = units[unit]?.[m?.unit];
    return scale ? datedValues(m, scale) : new Map<string, number>();
  });
  const dates = [...new Set(points.flatMap((p) => [...p.keys()]))].filter((d) => !end || d <= end).sort();
  const refs = [
    ...new Set(
      series.flatMap(
        ([key]) =>
          ms[key]?.source_refs
            .map((r) => (typeof r.source === "string" ? goldSourceLabel(r.source) : ""))
            .filter(Boolean) ?? [],
      ),
    ),
  ];
  return (
    <>
      <RatePlot
        names={dates}
        unit={unit}
        label={label}
        marks={series.map(([, name], i) => ({
          name,
          color: (["blue", "gold", "purple"] as const)[i % 3],
          data: dates.map((d) => points[i].get(d) ?? null),
        }))}
      />
      <small className="rates-caption">
        {refs.join("、") || "来源待核验"} · 留存的日期端点
        {dates.length ? ` · ${dates[0]} 至 ${dates[dates.length - 1]}` : ""}
      </small>
    </>
  );
}
export function RatesTable({ columns, rows }: { columns: string[]; rows: (string | number)[][] }) {
  return (
    <div className="rates-table-wrap">
      <table className="analysis-table reading-window-table">
        <thead>
          <tr>
            {columns.map((c) => (
              <th scope="col" key={c}>
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((c, j) =>
                j === 0 ? (
                  <th scope="row" key={j}>
                    {c}
                  </th>
                ) : (
                  <td key={j}>{c}</td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
