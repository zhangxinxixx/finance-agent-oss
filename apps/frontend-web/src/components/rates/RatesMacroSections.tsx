import { availableBy } from "@/adapters/editionEvidence";
import { Link } from "react-router-dom";
import type { MacroLatestResponse, LiquidityReadModel } from "@/types/market-monitor";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { WorkbenchEvidenceState, WorkbenchFedWatchSnapshot } from "@/hooks/useWorkbenchEvidence";
import {
  reportTopic,
  ResearchMetrics,
  ResearchRows,
  ResearchTake,
} from "@/components/gold-workspace/ResearchReadingLayout";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import { getStatusLabel } from "@/components/shared/statusMeta";
import { EndpointsPlot, Panel, RatePlot, RatesTable } from "./RatesCharts";
import { rateChange, reading, valueText, type Indicators } from "./ratesModel";

const pc = (v: number | null | undefined) => (v == null ? "—" : valueText(v, 2) + "%");
const probability = (v: number | null | undefined) => (v == null ? "—" : valueText(v * 100, 1) + "%");
type Report = GoldWorkspace["research"];

export function InflationAndGrowth({ macro, report }: { macro: MacroLatestResponse | null; report?: Report }) {
  const series = macro?.inflation?.series ?? {},
    growth = Object.values(macro?.growth?.metrics ?? {});
  const cpis = ["headline_cpi", "core_cpi"],
    names = ["总体 CPI", "核心 CPI"];
  const dates = [
    ...new Set(cpis.flatMap((k) => (series[k]?.observation_date ? [series[k].observation_date!] : []))),
  ].sort();
  const components = [
    ["energy", "能源"],
    ["food", "食品"],
    ["shelter", "住房"],
    ["core_goods", "核心商品"],
    ["services_ex_energy", "除能源服务"],
  ];
  const date = series.headline_cpi?.observation_date;
  return (
    <>
      <ResearchTake
        title="通胀与增长"
        text={
          reportTopic(report, "growth_inflation")?.judgment ||
          "按各指标的报告期核对 CPI、PCE、生产与就业的读数。"
        }
      />
      <div className="rates-figure-grid">
        <Panel title="CPI · 月度环比" note={dates.join(" · ") || "报告期待核验"}>
          <RatePlot
            label="CPI 已披露环比"
            names={dates}
            marks={cpis.map((k, i) => ({
              name: names[i],
              color: i ? "gold" : "blue",
              data: dates.map((d) => (series[k]?.observation_date === d ? series[k].mom_pct : null)),
            }))}
            unit="月环比 %"
            bars
          />
          <small>仅展示已存报告期；三月年化与单月环比各用自身口径。</small>
        </Panel>
        <Panel title="通胀读数与报告期">
          <RatesTable
            columns={["指标", "环比", "同比", "三月年化", "观察日"]}
            rows={[
              ["headline_cpi", "总体 CPI"],
              ["core_cpi", "核心 CPI"],
              ["headline_pce", "总体 PCE"],
              ["core_pce", "核心 PCE"],
              ["ppi_final_demand", "最终需求 PPI"],
            ].map(([k, label]) => [
              label,
              pc(series[k]?.mom_pct),
              pc(series[k]?.yoy_pct),
              pc(series[k]?.saar_3m_pct),
              series[k]?.observation_date || "—",
            ])}
          />
        </Panel>
        <Panel title="物价关键分项 · 同期环比" note={date || "观察日待核验"}>
          <RatePlot
            names={components.map(([, n]) => n)}
            unit="%"
            label="物价分项"
            bars
            marks={[
              {
                name: "同报告期环比",
                color: "purple",
                data: components.map(([k]) =>
                  date && series[k]?.observation_date === date ? series[k].mom_pct : null,
                ),
              },
            ]}
          />
        </Panel>
        <Panel title="需求与生产">
          <RatesTable
            columns={["指标", "观测值", "前值", "报告期", "来源"]}
            rows={growth.map((m) => [
              m.label,
              valueText(m.value) + (m.value == null ? "" : " " + m.unit),
              valueText(m.previous_value),
              m.reference_period || m.observation_date || "—",
              m.source || m.source_key || "—",
            ])}
          />
          {!growth.length && <p>当前快照没有增长与生产读数。</p>}
        </Panel>
      </div>
    </>
  );
}

export function liquidityIndicators(view: LiquidityReadModel | null | undefined) {
  const indicators: Indicators = {};
  if (view)
    for (const group of Object.values(view.groups))
      for (const m of group.metrics) {
        indicators[m.symbol] = { ...m, reason: m.quality?.reason ?? null };
      }
  return indicators;
}
const funding = [
  ["SOFR", "SOFR"],
  ["EFFR", "EFFR"],
  ["SOFR_MINUS_IORB", "SOFR−IORB"],
  ["HY_OAS", "HY OAS"],
] as const;
const quantities = [
  ["RESERVES", "银行准备金"],
  ["TGA_WEEKLY_AVERAGE", "TGA 周均余额"],
  ["ON_RRP_USAGE", "隔夜逆回购"],
] as const;
const spreadSymbols = new Set(["SOFR_MINUS_EFFR", "SOFR_MINUS_IORB", "EFFR_MINUS_IORB", "HY_OAS"]);
function liquidityLevel(ms: Indicators, k: string) {
  const m = ms[k];
  if (spreadSymbols.has(k)) {
    const v = reading(m);
    return v === null
      ? "—"
      : m.unit === "%"
        ? valueText(v * 100, 1) + " bp"
        : m.unit === "bp"
          ? valueText(v, 1) + " bp"
          : "—";
  }
  const v = reading(m);
  return v === null ? "—" : valueText(v, m.unit === "B" ? 3 : 2) + (m.unit === "B" ? " B USD" : " " + m.unit);
}
export function FundingWorkspace({
  ms,
  quantity,
  report,
  source,
}: {
  ms: Indicators;
  quantity: boolean;
  report?: Report;
  source: string;
}) {
  const list = quantity ? quantities : funding;
  const t = reportTopic(report, quantity ? "liquidity" : "credit");
  return (
    <>
      <ResearchTake
        title={quantity ? "资金数量" : "融资与信用"}
        text={
          t?.judgment ||
          (quantity
            ? "分开观察准备金、财政现金及隔夜逆回购的披露频率和数量变化。"
            : "用隔夜融资价格、利率走廊和信用利差交叉观察资金压力。")
        }
      />
      <ResearchMetrics
        label={quantity ? "数量披露" : "融资价格"}
        items={list.map(([k, label]) => ({
          label,
          value: liquidityLevel(ms, k),
          note: (ms[k]?.date || "日期待核验") + " · " + rateChange(ms[k], quantity ? "week" : "day"),
        }))}
      />
      <div className="rates-figure-grid">
        {quantity ? (
          <>
            {quantities.map(([k, label]) => (
              <Panel key={k} title={label} note={k === "ON_RRP_USAGE" ? "日频" : "周度披露"}>
                <EndpointsPlot ms={ms} series={[[k, label]]} label={label} unit="十亿美元" />
              </Panel>
            ))}
            <Panel title="如何解释数量变化">
              <ResearchRows
                rows={[
                  ["准备金", "核对同口径的周度余额变化。"],
                  ["财政账户", "区分周均余额与期末余额。"],
                  ["逆回购", "保留独立日频披露及观察时点。"],
                  ["下一验证", reportTopic(report, "liquidity")?.falsification],
                ]}
              />
            </Panel>
          </>
        ) : (
          <>
            <Panel title="隔夜利率 SOFR 与 EFFR">
              <EndpointsPlot
                ms={ms}
                series={[
                  ["SOFR", "SOFR"],
                  ["EFFR", "EFFR"],
                ]}
                label="隔夜融资利率"
                unit="%"
              />
            </Panel>
            <Panel title="信用利差 HY OAS">
              <EndpointsPlot ms={ms} series={[["HY_OAS", "高收益信用利差"]]} label="高收益债利差" unit="bp" />
            </Panel>
            <Panel title="融资走廊 · 同日价差">
              <EndpointsPlot
                ms={ms}
                series={[
                  ["SOFR_MINUS_IORB", "SOFR−IORB"],
                  ["EFFR_MINUS_IORB", "EFFR−IORB"],
                ]}
                label="已存走廊价差"
                unit="bp"
              />
            </Panel>
            <Panel title="融资核对">
              <RatesTable
                columns={["指标", "观察值", "日期", "相邻变化"]}
                rows={["IORB", "SOFR_MINUS_IORB", "EFFR_MINUS_IORB", "SOFR_MINUS_EFFR"].map((k) => [
                  k.replace("_MINUS_", "−"),
                  liquidityLevel(ms, k),
                  ms[k]?.date || "—",
                  rateChange(ms[k], "day"),
                ])}
              />
            </Panel>
          </>
        )}
      </div>
      <Panel title="资金压力交叉核对" note={source}>
        <RatesTable
          columns={["层次", "观察值", "观察日", "相邻变化"]}
          rows={[...funding, ...quantities].map(([k, label]) => [
            label,
            liquidityLevel(ms, k),
            ms[k]?.date || "—",
            rateChange(ms[k], "day"),
          ])}
        />
      </Panel>
    </>
  );
}

export function policyEditions(fedwatch: WorkbenchEvidenceState["fedwatch"]) {
  const all: WorkbenchFedWatchSnapshot[] = [];
  for (const snapshot of [fedwatch.data, ...(fedwatch.history.data ?? [])]) {
    if (snapshot?.snapshot_id && snapshot.as_of && !all.some((s) => s.snapshot_id === snapshot.snapshot_id))
      all.push(snapshot);
  }
  return all.sort((a, b) => Date.parse(b.as_of!) - Date.parse(a.as_of!));
}

export function PolicyPricing({
  fedwatch,
  ms,
  macroAsOf,
  availableAt,
  snapshots,
  current,
  onSelect,
  meetingDate,
  onSelectMeeting,
}: {
  fedwatch: WorkbenchEvidenceState["fedwatch"];
  ms: Indicators;
  macroAsOf: string | null;
  availableAt: string | null;
  snapshots: WorkbenchFedWatchSnapshot[];
  current: WorkbenchFedWatchSnapshot | undefined;
  onSelect: (id: string) => void;
  meetingDate: string | null;
  onSelectMeeting: (date: string) => void;
}) {
  const latest = fedwatch.data;
  const twoYKnown =
    availableBy(macroAsOf, current?.as_of) &&
    availableBy(availableAt, current?.as_of);
  const meetings = current?.meetings ?? [];
  const selected = meetingDate ? meetings.find((m) => m.meeting_date === meetingDate) : meetings[0];
  const range = current?.current_target_range;
  const history = snapshots
    .filter(
      (s) =>
        selected &&
        availableBy(s.as_of, current?.as_of) &&
        s.meetings.some((m) => m.meeting_date === selected.meeting_date),
    )
    .slice()
    .reverse();
  const report = !!current && current.snapshot_id === latest?.snapshot_id;
  const distribution = current?.snapshot_id && current.result_as_of && selected
    ? new URLSearchParams({ policy_at: current.snapshot_id, policy_result_at: current.result_as_of, meeting: selected.meeting_date })
    : null;
  return (
    <>
      <ResearchTake
        title="近端政策定价"
        text={
          selected
            ? `${researchTime(current?.as_of)} 的已存 FedWatch 分布中，${selected.meeting_date} 会议隐含利率为 ${pc(selected.expected_rate_pct)}。各会议按独立边际分布读取。`
            : "当前没有可核验的会议分布。政策读数与美债收益率独立核对。"
        }
        next="核对同一会议、同一目标区间和原快照时间，再比较政策定价的变化。"
      />
      <ResearchMetrics
        label="FedWatch 时点与政策"
        items={[
          {
            label: "已实施目标区间",
            value:
              range?.lower != null && range.upper != null
                ? valueText(range.lower) + "–" + valueText(range.upper) + "%"
                : "—",
            note: range?.effective_at ? researchTime(range.effective_at) : "生效时点未提供",
          },
          {
            label: "高于当前区间",
            value: probability(selected?.prob_above_current_target),
            note: selected?.meeting_date || "缺会议",
          },
          {
            label: "低于当前区间",
            value: probability(selected?.prob_below_current_target),
            note: selected?.meeting_date || "缺会议",
          },
          {
            label: "2Y 美债",
            value: twoYKnown ? pc(reading(ms.US02Y, "%")) : "—",
            note: twoYKnown ? ms.US02Y?.date || "日期未提供" : "所选快照当时缺少可核对的宏观版本",
          },
        ]}
      />
      <div className="rates-figure-grid">
        <Panel title="同会议重定价的历史快照" note={selected?.meeting_date}>
          <RatePlot
            label="同会议历史定价"
            unit="%"
            names={history.map((s) => researchTime(s.as_of).split(" 北京时间")[0])}
            marks={[
              {
                name: "隐含利率",
                color: "purple",
                points: true,
                data: history.map(
                  (s) =>
                    s.meetings.find((m) => m.meeting_date === selected?.meeting_date)?.expected_rate_pct ??
                    null,
                ),
              },
            ]}
          />
        </Panel>
        <Panel title="政策与市场价格分开">
          <ResearchRows
            rows={[
              ["来源时点", researchTime(current?.source_as_of)],
              ["结果归档", researchTime(current?.result_as_of)],
              ["读取身份", report ? "最近保存的 CME 快照" : current ? "所选历史快照" : "暂缺"],
              ["数据状态", getStatusLabel(report ? latest?.source_health?.status : current?.status, "source")],
              ["使用口径", "会议分布来自独立政策读模型；首次行动时点需要单独的联合路径证据。"],
            ]}
          />

        </Panel>
      </div>
      <Panel title="核对所选政策快照">
        <div className="rates-policy-controls">
          <label>
            归档时点{" "}
            <select value={current?.snapshot_id ?? ""} onChange={(e) => onSelect(e.target.value)}>
              {!current && <option value="" disabled>该快照暂不可读</option>}
              {snapshots.map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id!}>
                  {s.result_as_of ? researchTime(s.result_as_of) : "归档时点未提供"}
                </option>
              ))}
            </select>
          </label>
          <label>
            会议{" "}
            <select value={selected?.meeting_date ?? ""} onChange={(e) => onSelectMeeting(e.target.value)}>
              {meetingDate && !selected && <option value="" disabled>该档期未含所选会议</option>}
              {meetings.map((m) => (
                <option key={m.meeting_date}>{m.meeting_date}</option>
              ))}
            </select>
          </label>
        </div>
        {distribution ? (
          <Link className="gold-text-button" to={`/market-monitor?${distribution}#market-policy`}>查看该快照的完整会议分布 →</Link>
        ) : (
          <p>缺少可定位的政策快照或会议。</p>
        )}
      </Panel>
    </>
  );
}
