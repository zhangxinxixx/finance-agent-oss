import { operationStatusLabel } from "@/components/operations/operationsLabels";
import type { QualificationDecision, RunQualification } from "@/types/run-qualification";

const reasons: Record<string, string> = {
  stage_gate_passed: "本次运行的分析阶段门通过",
  stage_gate_blocked: "本次运行的分析阶段门未通过",
  stage_gate_evidence_missing: "缺少同版阶段门记录",
  run_not_successful: "本次运行未成功完成",
  publication_withheld: "本版档案登记为未放行",
  conflicting_report_publications: "同版发布记录存在冲突",
  verified_final_report: "同版报告登记及冻结材料已核验",
  final_report_verification_failed: "本版冻结材料未通过校验",
  final_publication_evidence_missing: "缺少本版最终发布回执",
  simulation_authority_missing: "缺少本版模拟授权",
};

export function RunQualificationSummary({ qualification, showRunStatus = true }: {
  qualification: RunQualification | null | undefined;
  showRunStatus?: boolean;
}) {
  const runStatus = qualification?.run_status;
  return (
    <dl aria-label="运行与资格" className="grid grid-cols-[repeat(auto-fit,minmax(8.5rem,1fr))] gap-x-4 gap-y-2 rounded-[var(--radius-md)] border border-[var(--border-faint)] px-3 py-2 text-[length:var(--type-body-sm)]">
      {showRunStatus ? (
        <div>
          <dt className="text-[var(--fg-4)]">任务状态</dt>
          <dd className="font-semibold text-[var(--fg-2)]">{runStatus && runStatus !== "unknown" ? operationStatusLabel(runStatus) : "未知"}</dd>
        </div>
      ) : null}
      <Decision label="阶段门" decision={qualification?.stage_gate} allowedLabel="通过" blockedLabel="未通过" />
      <Decision label="最终发布资格" decision={qualification?.final_publication} />
      <Decision label="模拟资格" decision={qualification?.simulation} />
    </dl>
  );
}

function Decision({ label, decision, allowedLabel = "已放行", blockedLabel = "未放行" }: {
  label: string;
  decision?: QualificationDecision;
  allowedLabel?: string;
  blockedLabel?: string;
}) {
  const status = decision?.status;
  const statusLabel = status === "allowed" ? allowedLabel : status === "blocked" ? blockedLabel : "未知";
  const reason = reasons[decision?.reason ?? ""] ?? "缺少本版资格记录";
  return (
    <div>
      <dt className="text-[var(--fg-4)]">{label}</dt>
      <dd className="font-semibold text-[var(--fg-2)]">{statusLabel}</dd>
      <dd className="text-[var(--fg-4)]">{reason}</dd>
    </div>
  );
}
