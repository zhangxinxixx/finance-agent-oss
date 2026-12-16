import { EvidenceRecordActions } from "./EvidenceRecordActions";
import { ResearchDetails } from "./ResearchDetails";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import {
  isKnownResultIdentity,
  type ResultIdentity,
} from "@/types/result-identity";

interface ResultIdentityBarProps {
  identity?: ResultIdentity | null;
  subjectLabel?: string;
  baselineLabel?: string;
  className?: string;
}

const relationshipLabels: Record<string, { label: string; tone: FAStatusTone }> = {
  same_effective_head: { label: "就是当前判断", tone: "up" },
  different_result: { label: "不是当前判断", tone: "warn" },
  unverified: { label: "还不能核对", tone: "warn" },
  unavailable: { label: "当前判断不可用", tone: "dim" },
};

const verificationLabels: Record<string, string> = {
  verified: "已核验",
  unverified: "未核验",
  unavailable: "不可用",
  invalid: "无效",
  accepted: "已接受",
  degraded: "降级",
  held: "沿用中",
  valid: "有效",
  NO_TRADE: "不交易",
  no_trade: "不交易",
  needs_verification: "待核验",
};

const reasonLabels: Record<string, string> = {
  gold_daily_close_prebootstrap_hold: "尚未建立首个可核验的 黄金日结基线",
  gold_direction_authority_invalid: "黄金日结方向基线校验未通过",
  gold_strategy_status_not_directional: "黄金日结未给出可用方向",
  gold_report_bundle_verified: "报告包及登记身份已核验",
  gold_effective_head_unavailable: "尚无可用正式基准",
  gold_live_baseline_same_effective_head: "当前策略基准与有效研究结果一致",
  gold_result_identity_same_effective_head: "正式结果与有效基线属于同一次研究结果",
  gold_result_identity_different_result: "正式结果与有效基线不同",
  gold_legacy_mainline_unverified: "旧黄金主线结果尚未核验",
  gold_mainline_run_id_unavailable: "黄金主线记录不完整",
  gold_mainline_artifact_unavailable: "黄金主线产物不可用",
  gold_report_identity_mismatch: "报告和当前判断不是同一版",
  gold_report_registry_receipt_mismatch: "报告登记对不上",
  gold_report_bundle_verification_failed: "报告核对没有通过",
  missing_result_identity: "还不能核对这份结果是不是当前判断",
  result_identity_schema_unknown: "这份核对记录暂时读不了",
};

function statusLabel(value: string | null | undefined): string {
  return value ? verificationLabels[value] ?? "待确认" : "未提供";
}

function reasonLabel(value: string | null | undefined): string {
  if (!value) return "未提供";
  const label = reasonLabels[value];
  return label ?? "还有一条限制没有说明，先不要当成当前判断";
}

function identityState(identity: ResultIdentity | null | undefined): {
  label: string;
  tone: FAStatusTone;
  description: string;
} {
  if (!identity) {
    return {
      label: "无法核验",
      tone: "warn",
      description: "还不能确认这份结果是不是当前判断。",
    };
  }
  if (!isKnownResultIdentity(identity)) {
    return {
      label: "无法核验",
      tone: "warn",
      description: "核对信息不完整，还不能确认是不是当前判断。",
    };
  }
  const relationship = relationshipLabels[identity.relationship.status] ?? relationshipLabels.unavailable;
  return {
    label: relationship.label,
    tone: relationship.tone,
    description: identity.relationship.reason_code
      ? reasonLabel(identity.relationship.reason_code)
      : identity.relationship.status === "same_effective_head"
        ? "这份结果就是当前判断。"
        : identity.relationship.status === "different_result"
          ? "这份结果不是当前判断。"
          : "还不能确认这份结果是不是当前判断。",
  };
}

export function ResultIdentityBar({
  identity,
  subjectLabel = "当前结果",
  baselineLabel = "当前有效基线",
  className = "",
}: ResultIdentityBarProps) {
  const state = identityState(identity);
  const known = isKnownResultIdentity(identity);
  const subject = known ? identity?.subject ?? null : null;
  const baseline = known ? identity?.effective_baseline ?? null : null;
  const subjectReason = known ? reasonLabel(subject?.reason_code) : "无法核验";
  const baselineReason = baseline
    ? reasonLabel(baseline.reason_code)
    : known
      ? "还没有当前判断可供对照。"
      : "还不能核对照。";

  return (
    <section
      aria-label="和当前判断的关系"
      className={`rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-2.5 ${className}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="fa-section-title">和当前判断的关系</span>
            <FAStatusPill tone={state.tone} dot={false}>{state.label}</FAStatusPill>
          </div>
          <p className="mt-1 text-[length:var(--type-body-sm)] leading-5 text-[var(--fg-3)]">{state.description}</p>
        </div>
      </div>

      <div className="mt-1 flex flex-wrap gap-2 text-[length:var(--type-caption)] text-[var(--fg-4)]">
        <span>{subjectLabel}：{known ? statusLabel(subject?.verification_status) : "未核验"}</span>
        <span>{baseline?.authority_ready ? "方向判断可用" : "方向判断不可用"}</span>
        {baseline?.held ? <span>沿用既有判断，尚未形成新判断</span> : null}
      </div>
      <ResearchDetails label="查看核验记录" className="mt-2 border-t border-[var(--border-faint)] pt-2">
        <p className="leading-5">{subjectLabel}：{subjectReason}</p>
        <p className="leading-5">{baselineLabel}：{baselineReason}</p>
        <EvidenceRecordActions record={identity} label="本次结果与有效基准的核验记录" />
      </ResearchDetails>
    </section>
  );
}

export function LegacyStrategyIdentityNotice({ className = "" }: { className?: string }) {
  return (
    <div className={`rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--fg-3)] ${className}`}>
      这份记录还没和当前判断对齐，不能当作现在的策略条件。
    </div>
  );
}
