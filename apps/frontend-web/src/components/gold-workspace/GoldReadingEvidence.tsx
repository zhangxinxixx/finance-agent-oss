import { useState } from "react";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { GoldImpactBadge } from "@/components/shared/GoldImpactBadge";
import { legacyGoldImpact } from "@/components/shared/goldImpactPresentation";
import { researchTime as beijingTime } from "./goldPresentation";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { factChange, factStatus, goldNumber } from "./GoldEvidenceMatrix";
import { changeTone, goldSourceLabel } from "./goldPresentation";
import { GoldResearchLinks } from "./GoldResearchLinks";
import { GoldReadingChangeChart } from "./GoldReadingVisuals";

const unitLabel = (value: string) => ({ bp: "基点", index: "点", tonnes: "吨", contracts: "手", B: "十亿美元",
  "USD/bbl": "美元/桶", "USD/oz": "美元/盎司", percent: "%", percentage_points: "百分点" }[value] ?? value);
const observed = (value: string | null) => beijingTime(value);

export function GoldReadingEvidence({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  const [selected, setSelected] = useState<string | null>(null);
  const fact = data.factors.find(row => row.key === selected);
  return <section className="fa-card gold-reading-evidence" aria-label="驱动证据">
    <header className="gold-section-header"><div><h2 className="fa-section-title">驱动证据</h2>
      <p className="fa-muted-text">历史或缺失数据不确认当前影响。</p></div><GoldResearchLinks data={data} only="report" /></header>
    <span id="gold-topics-full" aria-hidden="true" /><span id="gold-original" aria-hidden="true" />
    <GoldReadingChangeChart factors={data.factors} reviewOnly={reviewOnly} onInspect={key => setSelected(key)} />
    {data.factors.length ? <div className="gold-reading-table-scroll"><table className="gold-reading-evidence-table">
      <caption className="sr-only">选择指标可查看说明</caption>
      <thead><tr><th scope="col">指标</th><th scope="col">观测值／变化</th><th scope="col">对黄金的影响</th><th scope="col">数据日期</th></tr></thead>
      <tbody>{data.factors.map(row => {
        const macro = legacyGoldImpact(row.macro_effect.impact, reviewOnly, row.status);
        const short = legacyGoldImpact(row.impact, reviewOnly, row.status);
        return <tr key={row.key} data-evidence-factor={row.key} className={selected === row.key ? "is-selected" : ""}>
          <th scope="row"><button type="button" aria-expanded={selected === row.key} aria-controls="gold-evidence-explanation" onClick={() => setSelected(selected === row.key ? null : row.key)}>{row.label}</button></th>
          <td><strong>{row.value === null ? "未提供" : `${goldNumber(row.value)} ${unitLabel(row.unit)}`}</strong><small className={`gold-tone--${changeTone(row.change)}`}>{factChange(row)}</small></td>
          <td>{macro.label === short.label ? <GoldImpactBadge presentation={macro} />
            : <div className="gold-reading-impact"><span>长期 · <GoldImpactBadge presentation={macro} /></span><span>短线 · <GoldImpactBadge presentation={short} /></span></div>}</td>
          <td>{observed(row.observed_at).split(" ")[0]}<small className={`gold-reading-data-status gold-reading-data-status--${row.status}`}>{reviewOnly ? "读取时观测" : factStatus[row.status]}</small></td>
        </tr>;
      })}</tbody>
    </table></div> : <p className="fa-body-text">暂无可用驱动数据。</p>}
    <div id="gold-evidence-explanation" hidden={!fact} className="gold-reading-factor-detail" role="region" aria-label="指标说明">
      {fact ? <><header className="gold-section-header"><h3 className="fa-card-title">{fact.label}</h3><button type="button" className="gold-text-button" onClick={() => setSelected(null)}>收起</button></header>
        <p className="fa-body-text">{fact.interpretation || "该指标未提供独立解释。"}</p>
        <p className="fa-muted-text">{goldSourceLabel(fact.source)} · {observed(fact.observed_at)}</p></> : null}
    </div>
    <ResearchDetails label="数据来源与限制"><div role="region" aria-label="数据来源记录">
      <p className="fa-muted-text">研究截止 {beijingTime(data.research.research_identity?.data_as_of ?? data.research.as_of)}</p>
    </div>
      {data.warnings.map((warning, index) => <p key={index} className="fa-body-text">{warning}</p>)}
      {data.factors.map(row => <p key={row.key} className="fa-muted-text">{row.label} · {goldSourceLabel(row.source)} · {observed(row.observed_at)}</p>)}
    </ResearchDetails>
  </section>;
}
