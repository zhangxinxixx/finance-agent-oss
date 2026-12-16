import { Clock3, RefreshCw, Search } from "lucide-react";
import { FAFilterBar } from "@/components/shared/FAFilterBar";

function SelectPill({
  label,
  value,
  options,
  onChange,
  minWidth,
}: {
  label: string;
  value: string;
  options: Array<{ value: string; label: string }>;
  onChange: (value: string) => void;
  minWidth: string;
}) {
  return (
    <label className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-[12px] text-[var(--ink-3)]">
      <span className="text-[11px] font-medium text-[var(--ink-muted)]">{label}</span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="bg-transparent text-[12px] font-medium text-[var(--ink-1)] outline-none"
        style={{ minWidth }}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value} className="bg-[var(--bg-surface)] text-[var(--ink-1)]">
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function SettingsAuditFilters({
  query,
  onQueryChange,
  settingKey,
  onSettingKeyChange,
  actor,
  onActorChange,
  scope,
  onScopeChange,
  scopeOptions,
  action,
  onActionChange,
  actionOptions,
  timeWindow,
  onTimeWindowChange,
  timeWindowOptions,
  onRefresh,
}: {
  query: string;
  onQueryChange: (value: string) => void;
  settingKey: string;
  onSettingKeyChange: (value: string) => void;
  actor: string;
  onActorChange: (value: string) => void;
  scope: string;
  onScopeChange: (value: string) => void;
  scopeOptions: Array<{ value: string; label: string }>;
  action: string;
  onActionChange: (value: string) => void;
  actionOptions: Array<{ value: string; label: string }>;
  timeWindow: string;
  onTimeWindowChange: (value: string) => void;
  timeWindowOptions: Array<{ value: string; label: string }>;
  onRefresh: () => void;
}) {
  return (
    <FAFilterBar
      left={
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-[12px] text-[var(--ink-3)]">
            <Search size={13} className="text-[var(--ink-muted)]" />
            <input
              value={query}
              onChange={(event) => onQueryChange(event.target.value)}
              placeholder="搜索原因或技术标识"
              className="w-[210px] bg-transparent text-[12px] text-[var(--ink-1)] outline-none placeholder:text-[var(--ink-muted)]"
            />
          </label>
          <label className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-[12px] text-[var(--ink-3)]">
            <span className="text-[11px] font-medium text-[var(--ink-muted)]">键</span>
            <input
              value={settingKey}
              onChange={(event) => onSettingKeyChange(event.target.value)}
              placeholder="global.language"
              className="w-[150px] bg-transparent font-mono text-[12px] text-[var(--ink-1)] outline-none placeholder:text-[var(--ink-muted)]"
            />
          </label>
          <label className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-[12px] text-[var(--ink-3)]">
            <span className="text-[11px] font-medium text-[var(--ink-muted)]">操作者</span>
            <input
              value={actor}
              onChange={(event) => onActorChange(event.target.value)}
              placeholder="codex"
              className="w-[105px] bg-transparent text-[12px] text-[var(--ink-1)] outline-none placeholder:text-[var(--ink-muted)]"
            />
          </label>
          <SelectPill label="范围" value={scope} options={scopeOptions} onChange={onScopeChange} minWidth="96px" />
          <SelectPill label="动作" value={action} options={actionOptions} onChange={onActionChange} minWidth="96px" />
          <label className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 text-[12px] text-[var(--ink-3)]">
            <Clock3 size={13} className="text-[var(--ink-muted)]" />
            <select
              value={timeWindow}
              onChange={(event) => onTimeWindowChange(event.target.value)}
              className="min-w-[110px] bg-transparent text-[12px] font-medium text-[var(--ink-1)] outline-none"
            >
              {timeWindowOptions.map((option) => (
                <option key={option.value} value={option.value} className="bg-[var(--bg-surface)] text-[var(--ink-1)]">
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      }
      right={
        <button
          type="button"
          onClick={onRefresh}
          className="v338-btn v338-btn-sm"
        >
          <RefreshCw size={12.5} aria-hidden="true" />
          刷新
        </button>
      }
    />
  );
}
