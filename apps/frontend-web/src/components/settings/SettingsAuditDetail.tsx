import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { formatDateTime } from "@/lib/date";
import type { SettingsHistoryEntry } from "@/adapters/settings";
import { prettyJson, toneForAuditAction } from "./settingsAuditFormat";
import { settingsActionLabel, settingsActorLabel, settingsKeyLabel, settingsScopeLabel, settingsSourceLabel } from "./settingsFormat";

function DetailRow({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-2 text-[12.5px] text-[var(--ink-3)]">
      <span>{label}</span>
      <span className={`${mono ? "font-mono" : "font-semibold"} text-[var(--ink-1)]`}>{value}</span>
    </div>
  );
}

function ValueBlock({ title, value }: { title: string; value: string }) {
  return (
    <div>
      <div className="mb-1.5 text-[11.5px] font-semibold text-[var(--ink-muted)]">{title}</div>
      <pre className="max-h-[280px] overflow-y-auto overflow-x-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-subtle)] p-3 font-mono text-[11.5px] leading-5 text-[var(--ink-2)]">
        {value}
      </pre>
    </div>
  );
}

export function SettingsAuditEventDetail({
  entry,
  rollingBackAuditId,
  onRollback,
}: {
  entry: SettingsHistoryEntry | null;
  rollingBackAuditId: string | null;
  onRollback: (entry: SettingsHistoryEntry) => void;
}) {
  return (
    <section className="v338-panel space-y-4">
      <div className="v338-panel-head !mb-0">
        <div className="v338-panel-title">
          <h2>事件详情</h2>
        </div>
        {entry ? <FAStatusPill tone={toneForAuditAction(entry.action)}>{settingsActionLabel(entry.action)}</FAStatusPill> : null}
      </div>

      {entry ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-0.5 text-[11.5px] text-[var(--ink-3)]">
              {settingsScopeLabel(entry.scope)}
            </span>
            {entry.sourceKey ? (
              <span className="rounded-full border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-0.5 text-[11.5px] text-[var(--ink-3)]">
                {settingsSourceLabel(entry.sourceKey)}
              </span>
            ) : null}
          </div>

          <div className="space-y-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-subtle)] p-3.5">
            <DetailRow label="配置项" value={settingsKeyLabel(entry.settingKey)} />
            <DetailRow label="操作者" value={settingsActorLabel(entry.actor)} />
            <DetailRow label="发生时间" value={formatDateTime(entry.createdAt)} mono />
            <details className="border-t border-[var(--border)] pt-2 text-[11.5px] text-[var(--ink-muted)]">
              <summary className="cursor-pointer font-medium hover:text-[var(--ink-2)]">查看技术追踪标识</summary>
              <div className="mt-2"><EvidenceRecordActions label="脱敏审计标识" record={{ request_id: entry.requestId, audit_id: entry.auditId, setting_key: entry.settingKey, scope: entry.scope, source_key: entry.sourceKey }} /></div>
            </details>
          </div>

          {entry.scope === "secret" ? (
            <div className="rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3.5 py-2.5 text-[12px] leading-relaxed text-[var(--warn)]">密钥事件只保留状态和脱敏追踪标识，密钥值不在审计详情中展示。</div>
          ) : (
            <div className="grid gap-3">
              <ValueBlock title="变更前配置结构" value={prettyJson(entry.oldValueJson)} />
              <ValueBlock title="变更后配置结构" value={prettyJson(entry.newValueJson)} />
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border)] pt-3">
            <div className="text-[12px] text-[var(--ink-3)]">{entry.reason ?? "未提供备注"}</div>
            {entry.scope !== "secret" && entry.action !== "rollback" && entry.auditId ? (
              <button
                type="button"
                disabled={rollingBackAuditId === entry.auditId}
                onClick={() => onRollback(entry)}
                className="v338-btn v338-btn-sm disabled:cursor-not-allowed disabled:opacity-50"
              >
                {rollingBackAuditId === entry.auditId ? "回滚中..." : "回滚此事件"}
              </button>
            ) : (
              <div className="text-[11.5px] text-[var(--ink-muted)]">
                {entry.scope === "secret" ? "密钥事件不支持回滚" : "回滚事件不再提供再次回滚"}
              </div>
            )}
          </div>
        </>
      ) : (
        <FAEmptyState title="请选择一条事件" description="从左侧列表选择一条设置变更记录查看详情。" className="p-6" />
      )}
    </section>
  );
}

export const SettingsAuditDetail = SettingsAuditEventDetail;
