import { beijingTime } from "@/components/dashboard/DashboardResearchBriefModel";
import type { ResearchEvidenceBinding } from "@/types/research-evidence";

const timeText = (value: string | null | undefined) => value?.trim() ? beijingTime(value) : "未知";
const identityText = (value: string | null | undefined) => value?.trim() || "未提供";

/** Saved research timestamps are independent audit fields; this component never projects validity. */
export function ResearchContextMeta({ identity, evaluationAt }: {
  identity: ResearchEvidenceBinding | null;
  evaluationAt: string | null;
}) {
  return (
    <div className="research-context-meta" aria-label="已存研究时间上下文">
      <dl>
        <div><dt>研究截止</dt><dd>{timeText(identity?.as_of)}</dd></div>
        <div><dt>本次评估</dt><dd>{timeText(evaluationAt)}</dd></div>
        <div><dt>研究有效截止</dt><dd>{timeText(identity?.valid_until)}</dd></div>
      </dl>
      {identity ? <p className="fa-faint-text">保存身份（审计，不代表当前来源核验）：研究 {identityText(identity.research_version)} · 规则 {identityText(identity.rule_version)}</p> : null}
    </div>
  );
}
