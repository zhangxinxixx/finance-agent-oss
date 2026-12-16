import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { RatesEdition, RateWindow } from "@/adapters/ratesEdition";
import {
  reportTopic,
  ResearchTake,
  ResearchMetrics,
  ResearchRows,
} from "@/components/gold-workspace/ResearchReadingLayout";
import { EndpointsPlot, RatePlot, Panel, RatesTable } from "./RatesCharts";
import {
  base,
  comparison,
  datedValues,
  periods,
  rateChange,
  reading,
  signed,
  slopes,
  spreads,
  tenorLabel,
  valueText,
  type Indicators,
} from "./ratesModel";

export type Section =
  | "curve"
  | "turning"
  | "real"
  | "transmission"
  | "policy"
  | "inflation"
  | "liquidity"
  | "quantity"
  | "research";
export const rateSections = [
  { key: "curve", label: "名义曲线" },
  { key: "turning", label: "美债拐点" },
  { key: "real", label: "实际利率与美元" },
  { key: "transmission", label: "利率传导" },
  { key: "policy", label: "政策路径" },
  { key: "inflation", label: "通胀与增长" },
  { key: "liquidity", label: "融资与信用" },
  { key: "quantity", label: "流动性数量" },
] as const;
type Props = { ms: Indicators; report?: GoldWorkspace["research"]; period: RateWindow; controls?: ReactNode };
const percent = (v: number | null | undefined) => (v == null ? "—" : valueText(v) + "%");

export function WindowPicker({
  ms,
  period,
  select,
}: {
  ms: Indicators;
  period: RateWindow;
  select: (p: RateWindow) => void;
}) {
  return (
    <label className="rates-window-control">
      比较基准{" "}
      <select value={period} onChange={(e) => select(e.target.value as RateWindow)}>
        {periods.map((p) => {
          const { start, end } = comparison(ms, p.key);
          const label = p.key === "month" && start && end && start.slice(0,7) !== end.slice(0,7) ? "月变化" : p.label;
          return <option key={p.key} value={p.key}>{label} · {start ?? "未提供"}</option>;
        })}
      </select>
    </label>
  );
}

export function MetricStrip({
  ms,
  keys,
  period = "day",
}: {
  ms: Indicators;
  keys: [string, string][];
  period?: RateWindow;
}) {
  return (
    <ResearchMetrics
      label="宏观利率读数"
      items={keys.map(([key, label]) => {
        const m = ms[key],
          v = reading(m),
          unit = m?.unit || "";
        return {
          label,
          value:
            v === null
              ? "—"
              : valueText(v) + (unit === "%" ? "%" : unit === "index" ? "" : unit === "B" ? " B" : " " + unit),
          note: (m?.date || "日期待核验") + " · " + rateChange(m, period),
        };
      })}
    />
  );
}

export function NominalCurve({ ms, report, period, controls }: Props) {
  const { start, end, rows } = comparison(ms, period);
  const ten = rows.find((row) => row.key === "US10Y"),
    slope10y2y = ms.YIELD_SPREAD_10Y_2Y,
    slope2y3m = ms.YIELD_SPREAD_2Y_3M,
    slope30y10y = ms.YIELD_SPREAD_30Y_10Y;
  const dates = [
    ...new Set(
      rows.flatMap((r) => {
        const m = ms[r.key];
        return m?.date && base(m, "day") ? [m.date] : [];
      }),
    ),
  ].sort();
  const topic = reportTopic(report, "treasury_turn");

  const spreadBp = (m: Indicators[string]) => {
    const v = reading(m, "%");
    return v !== null ? v * 100 : null;
  };
  const s10y2yBp = spreadBp(slope10y2y);
  const s2y3mBp = spreadBp(slope2y3m);
  const s30y10yBp = spreadBp(slope30y10y);

  const spotlightKpis = [
    ...(["US03M", "US02Y", "US05Y", "US10Y", "US30Y"] as const).map((key) => {
      const r = rows.find((x) => x.key === key);
      return {
        label: tenorLabel(key),
        value: percent(r?.current),
        note: signed(r?.bp),
        tone: (key === "US10Y" ? "blue" : "neutral") as "blue" | "neutral",
      };
    }),
    {
      label: "10Y − 2Y 利差",
      value: s10y2yBp !== null ? signed(s10y2yBp) : "—",
      note: slope10y2y?.date ? `${slope10y2y.date} 实测斜率` : "缺同日利差",
      tone: (s10y2yBp !== null && s10y2yBp < 0 ? "pressure" : "gold") as "pressure" | "gold",
    },
  ];

  const gaugeItems = [
    {
      title: "10Y − 2Y 关键期限斜率",
      bp: s10y2yBp,
      leftNote: slope10y2y?.date ? `观察日 ${slope10y2y.date}` : "未登记利差",
      rightNote: s10y2yBp === null ? "待核" : s10y2yBp >= 0 ? "正斜率形态" : "倒挂压制",
      tone: s10y2yBp !== null && s10y2yBp < 0 ? "is-bad" : "is-warn",
    },
    {
      title: "2Y − 3M 政策预期斜率",
      bp: s2y3mBp,
      leftNote: slope2y3m?.date ? `观察日 ${slope2y3m.date}` : "未登记利差",
      rightNote: `2Y ${percent(rows.find((r) => r.key === "US02Y")?.current)}`,
      tone: s2y3mBp !== null && s2y3mBp < 0 ? "is-bad" : "is-ok",
    },
    {
      title: "30Y − 10Y 超长端期限溢价段",
      bp: s30y10yBp,
      leftNote: slope30y10y?.date ? `观察日 ${slope30y10y.date}` : "未登记利差",
      rightNote: `30Y ${percent(rows.find((r) => r.key === "US30Y")?.current)}`,
      tone: "is-warn",
    },
  ];

  const maxAbsGauge = Math.max(
    60,
    ...gaugeItems.map((g) => (g.bp !== null ? Math.abs(g.bp) : 0)),
  );

  return (
    <>
      <ResearchTake
        title="美债名义收益率曲线"
        text={
          end
            ? `${end} 的 10Y 名义收益率为 ${percent(ten?.current)}。${start ? `相对 ${start} 的已存变化为 ${signed(ten?.bp)}。` : "本窗口尚无合格比较基准。"}${slope10y2y?.date === end && reading(slope10y2y, "%") !== null ? `同日 10Y−2Y 利差为 ${signed(slope10y2y.value! * 100)}。` : ""}`
            : "当前版本没有可读取的名义曲线观测。"
        }
        next={topic?.falsification || "将短端政策定价、长端供需与实际利率分别核对。"}
        kpis={spotlightKpis}
        controls={controls}
      />
      <div className="rates-figure-grid">
        <Panel title="完整名义曲线对照">
          <RatePlot
            label="名义曲线对照"
            unit="收益率 %"
            names={rows.map((r) => r.label)}
            marks={[
              { name: end || "当前", color: "blue", data: rows.map((r) => r.current) },
              { name: start || "基准未提供", color: "purple", dashed: true, data: rows.map((r) => r.previous) },
            ]}
          />
          <small>横轴为已登记期限。同一曲线仅连接同日观测；每个缺失期限保留空档。</small>
        </Panel>
        <Panel title="关键期限斜率定位标尺">
          <div className="v338-tg-list">
            {gaugeItems.map((g) => {
              const pct =
                g.bp !== null
                  ? Math.max(8, Math.min(100, ((g.bp + maxAbsGauge) / (2 * maxAbsGauge)) * 100))
                  : 0;
              return (
                <div key={g.title} className="v338-tg-row">
                  <div className="v338-tg-meta">
                    <strong>{g.title}</strong>
                    <span className="v338-num">{g.bp !== null ? signed(g.bp) : "暂缺"}</span>
                  </div>
                  <div className="v338-tg-track">
                    {g.bp !== null ? (
                      <div className={`v338-tg-fill ${g.tone}`} style={{ width: `${pct.toFixed(1)}%` }} />
                    ) : null}
                    <div className="v338-tg-mark" style={{ left: "50%" }} title="0 bp 零轴" />
                  </div>
                  <div className="v338-tg-foot">
                    <span>{g.leftNote}</span>
                    <span>{g.rightNote}</span>
                  </div>
                </div>
              );
            })}
          </div>
          <small>中线标记 0 bp（正斜率 vs 倒挂分界）；仅展示后端实测期限利差，缺失不补算。</small>
        </Panel>
        <Panel title="各期限变动（bp）">
          <RatePlot
            label="各期限变化"
            names={rows.map((r) => r.label)}
            unit="基点"
            bars="signed"
            marks={[
              {
                name: start && end ? start + " → " + end : "所选窗口",
                color: "gold",
                data: rows.map((r) => r.bp),
              },
            ]}
          />
        </Panel>
        <Panel title="收益率变化热图 · 相邻观察日">
          <div className="rates-table-wrap">
            <table className="analysis-table rates-table-heat">
              <thead>
                <tr>
                  <th>观察日</th>
                  {rows.map((r) => (
                    <th key={r.key}>{r.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {dates.map((date) => (
                  <tr key={date}>
                    <th>{date}</th>
                    {rows.map((r) => {
                      const m = ms[r.key],
                        a = base(m, "day");
                      const v = m?.date === date && m.unit === "%" && a?.change != null ? a.change * 100 : null;
                      return (
                        <td
                          key={r.key}
                          data-sign={v === null ? undefined : Math.sign(v)}
                          title={a ? `${a.date} → ${m.date}` : "缺少前值"}
                        >
                          {signed(v)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>仅列已存相邻观测变化。单元格可核对实际起止日。</small>
        </Panel>
      </div>
      <Panel title="关键斜率演变">
        <EndpointsPlot
          ms={ms}
          series={spreads.map((k, i) => [k, slopes[i]])}
          unit="bp"
          label="已存期限利差"
        />
      </Panel>
      <details className="analysis-panel">
        <summary>查看所选窗口的原值和变化</summary>
        <RatesTable
          columns={["期限", "本期 %", "基准 %", "变化 bp"]}
          rows={rows.map((r) => [r.label, valueText(r.current), valueText(r.previous), signed(r.bp)])}
        />
      </details>
    </>
  );
}
export function RealRates({ ms, report }: Props) {
  const t = reportTopic(report, "real_rates");
  const kpis = (
    [
      ["US10Y", "10Y 名义"],
      ["REAL10Y", "10Y 实际（TIPS）"],
      ["BREAKEVEN_10Y", "10Y 补偿代理"],
      ["BROAD_DOLLAR", "广义美元"],
    ] as const
  ).map(([key, label]) => {
    const m = ms[key],
      v = reading(m),
      unit = m?.unit || "";
    return {
      label,
      value: v === null ? "—" : valueText(v) + (unit === "%" ? "%" : unit === "index" ? "" : " " + unit),
      note: (m?.date || "日期待核验") + " · " + rateChange(m, "day"),
      tone: (key === "REAL10Y" ? "support" : key === "US10Y" ? "blue" : "neutral") as
        | "support"
        | "blue"
        | "neutral",
    };
  });
  return (
    <>
      <ResearchTake
        title="实际利率与美元"
        text={t?.judgment || "对照同期限名义、官方 TIPS 实际收益率与通胀补偿，并单独查看美元指数。"}
        next={t?.falsification || "同时核对 10Y 实际利率与广义美元/DXY 方向是否共振。"}
        kpis={kpis}
      />
      <div className="rates-figure-grid">
        <Panel title="10Y 实际利率">
          <EndpointsPlot ms={ms} series={[["REAL10Y", "官方 10Y 实际利率"]]} unit="%" label="10Y 实际利率" />
        </Panel>
        <Panel title="10Y 名义减实际 · 补偿代理">
          <EndpointsPlot
            ms={ms}
            series={[["BREAKEVEN_10Y", "同期限国债曲线补偿代理"]]}
            unit="%"
            label="10Y 补偿代理"
          />
          <small>直接 T10YIE 与两条国债曲线的补偿代理分别记录。</small>
        </Panel>
        <Panel title="广义美元指数 · H.10">
          <EndpointsPlot ms={ms} series={[["BROAD_DOLLAR", "广义美元指数"]]} unit="指数点" label="广义美元" />
          <small>
            DXY 独立读数 {valueText(reading(ms.DXY))} · {ms.DXY?.date || "日期待核验"}
          </small>
        </Panel>
        <Panel title="实际收益率各期限">
          <RatesTable
            columns={["期限", "利率 %", "相邻变动", "观察日"]}
            rows={["REAL5Y", "REAL7Y", "REAL10Y", "REAL20Y", "REAL30Y"].map((k) => [
              tenorLabel(k),
              valueText(reading(ms[k], "%")),
              rateChange(ms[k], "day"),
              ms[k]?.date || "—",
            ])}
          />
          {reading(ms.REAL_10Y) != null && (
            <small>
              另存的合成估算 REAL_10Y · {percent(ms.REAL_10Y.value)} · {ms.REAL_10Y.date}
            </small>
          )}
        </Panel>
      </div>
    </>
  );
}
export function Transmission({
  ms,
  report,
  period,
  spot,
  controls,
}: Props & { spot: GoldWorkspace["price"] | undefined }) {
  const { start, end } = comparison(ms, period),
    t = reportTopic(report, "gold_response");
  const matched = (key: string) => {
    const m = ms[key],
      a = base(m, period);
    return m?.date === end && start && a?.date === start && reading(m, "%") !== null
      ? rateChange(m, period)
      : "—";
  };
  return (
    <>
      <ResearchTake
        title="机会成本与传导"
        text={
          start && end
            ? `${start} 至 ${end}，10Y 名义变动 ${matched("US10Y")}，实际变动 ${matched("REAL10Y")}，通胀补偿代理变动 ${matched("BREAKEVEN_10Y")}。`
            : "此比较窗口缺少完整的同期限利率端点。"
        }
        next={t?.falsification || "在相同的观察起止日追踪实际利率、美元及黄金价格反应。"}
        kpis={[
          ...(["US10Y", "REAL10Y", "BREAKEVEN_10Y"] as const).map((k, i) => ({
            label: ["名义 10Y", "实际 10Y", "通胀补偿代理"][i],
            value: percent(reading(ms[k], "%")),
            note: matched(k),
            tone: (i === 1 ? "support" : i === 0 ? "blue" : "gold") as "support" | "blue" | "gold",
          })),
          {
            label: "XAUUSD 独立报价",
            value: valueText(spot?.value),
            note: spot?.observed_at ? spot.observed_at.slice(0, 10) : "观察时点未提供",
            tone: "gold" as const,
          },
        ]}
        controls={controls}
      />
      <div className="rates-figure-grid">
        <Panel title="名义变化拆解 · 同期限">
          <RatesTable
            columns={["期限", "名义 %", "实际 %", "补偿 %", "Δ名义", "Δ实际", "Δ补偿"]}
            rows={[5, 7, 10, 20, 30].map((n) => {
              const keys = [`US${String(n).padStart(2, "0")}Y`, `REAL${n}Y`, `BREAKEVEN_${n}Y`];
              return [
                n + "Y",
                ...keys.map((k) => valueText(ms[k]?.date === end ? reading(ms[k], "%") : null)),
                ...keys.map(matched),
              ];
            })}
          />
        </Panel>
        <Panel title="10Y 名义 / 实际 / 补偿代理">
          <EndpointsPlot
            ms={ms}
            series={[
              ["US10Y", "名义"],
              ["REAL10Y", "实际"],
              ["BREAKEVEN_10Y", "补偿代理"],
            ]}
            label="10年期原值"
            unit="%"
          />
        </Panel>
      </div>
      <Panel title="利率变化如何改变黄金交易环境">
        <ResearchRows
          rows={[
            ["实际利率渠道", reportTopic(report, "real_rates")?.transmission],
            ["黄金价格接受", t?.response],
            ["反证与下一验证", t?.falsification],
          ]}
        />
        <Link to="/dashboard/analysis#research-explanation">进入黄金背离诊断 →</Link>
      </Panel>
    </>
  );
}
const turnKeys = ["US02Y", "US10Y", "US30Y"];
export function Turning({
  ms,
  edition,
  cutoff,
  side,
  choose,
}: {
  ms: Indicators;
  edition: RatesEdition | null;
  cutoff: string | null;
  side: string | null;
  choose: (k: string, v: string) => void;
}) {
  const dates = [...new Set(turnKeys.flatMap((k) => [...datedValues(ms[k]).keys()]))].sort();
  const reportDay = edition?.macro.trade_date;
  const observationDays = reportDay && dates.length ? [...new Set([...dates, reportDay])].sort() : dates;
  const selected = cutoff || observationDays[observationDays.length - 1];
  const validDate = observationDays.includes(selected);
  const isTop = side !== "bottom";
  const turn = validDate && selected === reportDay ? edition?.turn : undefined;
  const sample = (key: string) => {
    if (!validDate) return undefined;
    const pts = [...datedValues(ms[key])].filter(([d]) => d <= selected).sort(([a], [b]) => a.localeCompare(b));
    return pts[pts.length - 1];
  };
  const phase = (k: string) =>
    turn?.[k]?.phase === "UNCONFIRMED" ? "转向未确认" : turn?.[k]?.phase || "该日未存裁决";
  return (
    <>
      <div className="rates-turn-controls">
        <label className="rates-window-control">
          诊断观察截止{" "}
          <select value={selected || ""} onChange={(e) => choose("through", e.target.value)}>
            {cutoff && !observationDays.includes(cutoff) && (
              <option value={cutoff}>{cutoff} · 无留存记录</option>
            )}
            {observationDays.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
        </label>
        <div className="analysis-segment" role="group" aria-label="诊断方向">
          {[
            ["top", "见顶诊断"],
            ["bottom", "见底诊断"],
          ].map(([v, l]) => (
            <button
              type="button"
              key={v}
              aria-pressed={isTop === (v === "top")}
              onClick={() => choose("turn", v)}
            >
              {l}
            </button>
          ))}
        </div>
      </div>
      <ResearchTake
        title="美债拐点"
        text={
          !validDate
            ? "所选日期未留存期限读数，选择已登记的观察日后可查看该窗端点。"
            : turnKeys.map((k) => `${tenorLabel(k)} ${phase(k)}`).join("，") + "。"
        }
        next={
          isTop
            ? "核对高点后的回落、突破与独立回测。以保存的原结构、确认记录和失效位复核见顶条件。"
            : "核对低点后的回升、突破与独立回测。以保存的原结构、确认记录和失效位复核见底条件。"
        }
      />
      <div className="rates-three">
        {turnKeys.map((k) => (
          <Panel key={k} title={tenorLabel(k) + " 名义收益率"} note={phase(k)}>
            <b className="rates-big">{percent(sample(k)?.[1])}</b>
            <EndpointsPlot
              ms={ms}
              series={[[k, tenorLabel(k)]]}
              label={tenorLabel(k) + "留存曲线"}
              unit="%"
              end={validDate ? selected : "0000"}
            />
          </Panel>
        ))}
      </div>
      <Panel title="分期限判断与改判">
        <RatesTable
          columns={["期限", "观察日期", "保存状态", "下一验证", "失效边界"]}
          rows={turnKeys.map((k) => [
            tenorLabel(k),
            sample(k)?.[0] || "—",
            phase(k),
            turn?.[k]?.next || "未保存",
            turn?.[k]?.invalidation || "未保存",
          ])}
        />
      </Panel>
      <Panel title="观察边界">
        <p>报告诊断只在其研究截止日展示。回看较早观测日时，图表截取该日及以前的留存端点。分期限的传导、反证和改判条件见上方本版研究判断。</p>
      </Panel>
    </>
  );
}
