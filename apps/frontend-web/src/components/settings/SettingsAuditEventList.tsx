import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { formatDateTime } from "@/lib/date";
import type { SettingsHistoryEntry } from "@/adapters/settings";
import { toneForAuditAction } from "./settingsAuditFormat";
import { settingsActionLabel, settingsActorLabel, settingsKeyLabel, settingsScopeLabel, settingsSourceLabel } from "./settingsFormat";

function AuditItem({
  entry,
  active,
  onSelect,
}: {
  entry: SettingsHistoryEntry;
  active: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={[
        "w-full rounded-[var(--radius-md)] border px-3.5 py-2.5 text-left transition-colors",
        active
          ? "border-[var(--gold-border)] bg-[var(--gold-soft)]"
          : "border-[var(--border)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]",
      ].join(" ")}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-[13px] font-semibold text-[var(--ink-1)]">{settingsKeyLabel(entry.settingKey)}</div>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11.5px] text-[var(--ink-muted)]">
            <span>{settingsActorLabel(entry.actor)}</span>
            <span>·</span>
            <span className="fa-num">{formatDateTime(entry.createdAt)}</span>
          </div>
        </div>
        <FAStatusPill tone={toneForAuditAction(entry.action)}>{settingsActionLabel(entry.action)}</FAStatusPill>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-[var(--ink-3)]">
        <span className="rounded-full border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-0.5">{settingsScopeLabel(entry.scope)}</span>
        {entry.sourceKey ? (
          <span
            title={entry.sourceKey}
            className="inline-block max-w-[200px] truncate rounded-full border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-0.5"
          >
            {settingsSourceLabel(entry.sourceKey)}
          </span>
        ) : null}
      </div>
      <div className="mt-1.5 line-clamp-2 text-[12px] leading-relaxed text-[var(--ink-3)]">{entry.reason ?? "未提供备注"}</div>
    </button>
  );
}

export function SettingsAuditEventList({
  entries,
  selectedAuditId,
  onSelect,
  emptyKind = "filtered",
}: {
  entries: SettingsHistoryEntry[];
  selectedAuditId: string | null;
  onSelect: (auditId: string | null) => void;
  emptyKind?: "ledger" | "filtered" | "unread";
}) {
  return (
    <section className="v338-panel">
      <div className="v338-panel-head">
        <div className="v338-panel-title">
          <h2>事件列表</h2>
        </div>
        <span className="text-[12px] text-[var(--ink-muted)] fa-num">{entries.length} 条记录</span>
      </div>
      {entries.length === 0 ? (
        <FAEmptyState
          title={emptyKind === "ledger" ? "审计账本暂无事件" : emptyKind === "unread" ? "审计历史没有读到" : "没有匹配的审计事件"}
          description={
            emptyKind === "ledger"
              ? "当前设置历史是 0 条。这是空账本，不是筛选未命中。"
              : emptyKind === "unread"
                ? "这次读取失败，不能把空列表当成零事件。"
                : "调整过滤条件后再试，或者清空筛选查看完整历史。"
          }
          className="p-6"
        />
      ) : (
        <div className="max-h-[calc(100vh-300px)] space-y-2 overflow-y-auto pr-1">
          {entries.map((entry) => (
            <AuditItem
              key={entry.auditId ?? `${entry.settingKey}-${entry.createdAt}`}
              entry={entry}
              active={selectedAuditId === entry.auditId}
              onSelect={() => onSelect(entry.auditId)}
            />
          ))}
        </div>
      )}
    </section>
  );
}
