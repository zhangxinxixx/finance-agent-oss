import { useEffect, useMemo, useState } from "react";
import { FAWarningBanner } from "@/components/shared/FAWarningBanner";
import { LoadingSkeleton } from "@/components/shared/LoadingSkeleton";
import { DEFAULT_SETTINGS_OPERATOR, getSettingsOperator, setSettingsOperator, fetchSettingsHistory, rollbackSettingsEvent, type SettingsHistoryEntry } from "@/adapters/settings";
import {
  SettingsAuditEventDetail,
  SettingsAuditEventList,
  SettingsAuditFilters,
  SettingsAuditSummary,
} from "@/components/settings/SettingsAuditPanels";
import { settingsScopeLabel } from "@/components/settings/settingsFormat";
import { readingErrorMessage } from "@/components/reading/readingFormat";

type AuditScopeFilter = "all" | "global" | "source" | "secret";
type AuditActionFilter = "all" | "set" | "reset" | "rollback";
type AuditWindowFilter = "all" | "1" | "7" | "30";

const SCOPE_OPTIONS: Array<{ value: AuditScopeFilter; label: string }> = [
  { value: "all", label: "全部范围" },
  { value: "global", label: "全局" },
  { value: "source", label: "数据源" },
  { value: "secret", label: "密钥" },
];

const ACTION_OPTIONS: Array<{ value: AuditActionFilter; label: string }> = [
  { value: "all", label: "全部动作" },
  { value: "set", label: "写入" },
  { value: "reset", label: "清除" },
  { value: "rollback", label: "回滚" },
];

const WINDOW_OPTIONS: Array<{ value: AuditWindowFilter; label: string }> = [
  { value: "all", label: "全部时间" },
  { value: "1", label: "近 24 小时" },
  { value: "7", label: "近 7 天" },
  { value: "30", label: "近 30 天" },
];

export function SettingsAuditPage() {
  const [scope, setScope] = useState<AuditScopeFilter>("all");
  const [action, setAction] = useState<AuditActionFilter>("all");
  const [actor, setActor] = useState("");
  const [settingKey, setSettingKey] = useState("");
  const [query, setQuery] = useState("");
  const [timeWindow, setTimeWindow] = useState<AuditWindowFilter>("all");
  const [selectedAuditId, setSelectedAuditId] = useState<string | null>(null);
  const [entries, setEntries] = useState<SettingsHistoryEntry[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [rollingBackAuditId, setRollingBackAuditId] = useState<string | null>(null);

  const [operator, setOperator] = useState(getSettingsOperator);
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision((current) => current + 1);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setIsLoading(true);
    setError(null);
    fetchSettingsHistory({
      limit: 100,
      scope: scope === "all" ? undefined : scope,
      action: action === "all" ? undefined : action,
      actor: actor.trim() || undefined,
      settingKey: settingKey.trim() || undefined,
      query: query.trim() || undefined,
      days: timeWindow === "all" ? undefined : Number(timeWindow),
    }, signal).then((history) => {
      if (signal.aborted) return;
      setEntries(history);
      setSelectedAuditId((current) => current && history.some((entry) => entry.auditId === current) ? current : history[0]?.auditId ?? null);
    }).catch((cause) => {
      if (signal.aborted) return;
      setError(readingErrorMessage(cause, "无法加载设置审计历史，请稍后重试。"));
      setEntries([]);
      setSelectedAuditId(null);
    }).finally(() => {
      if (!signal.aborted) setIsLoading(false);
    });
    return () => controller.abort();
  }, [scope, action, actor, settingKey, query, timeWindow, revision]);

  const selectedEntry = useMemo(
    () => entries.find((entry) => entry.auditId === selectedAuditId) ?? entries[0] ?? null,
    [entries, selectedAuditId],
  );

  const rollbackableCount = useMemo(
    () => entries.filter((entry) => entry.scope !== "secret" && entry.action !== "rollback" && Boolean(entry.auditId)).length,
    [entries],
  );

  async function handleRollback(entry: SettingsHistoryEntry) {
    if (!entry.auditId) return;
    setRollingBackAuditId(entry.auditId);
    setError(null);
    try {
      await rollbackSettingsEvent(entry.auditId, {
        actor: getSettingsOperator(),
        reason: `rollback ${entry.settingKey}`,
        request_id: `settings-audit-rollback-${entry.auditId}-${Date.now()}`,
      });
      refresh();
    } catch (cause) {
      setError(readingErrorMessage(cause, "回滚失败，请稍后重试。"));
    } finally {
      setRollingBackAuditId(null);
    }
  }

  return (
    <div className="finance-page-shell">
      <div className="space-y-4">
        <SettingsAuditSummary
          entriesCount={entries.length}
          rollbackableCount={rollbackableCount}
          selectedAuditId={selectedEntry?.auditId ?? null}
          scopeLabel={scope === "all" ? "全部" : settingsScopeLabel(scope)}
        />

        <label className="flex items-center gap-2 text-[12px] text-[var(--fg-3)]">
          本机设置写入操作人
          <input
            value={operator}
            placeholder={DEFAULT_SETTINGS_OPERATOR}
            maxLength={128}
            onChange={(event) => {
              setOperator(event.target.value);
              setSettingsOperator(event.target.value);
            }}
            onBlur={() => setOperator(getSettingsOperator())}
            className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-panel)] px-2 py-1"
          />
        </label>
        <SettingsAuditFilters
          query={query}
          onQueryChange={setQuery}
          settingKey={settingKey}
          onSettingKeyChange={setSettingKey}
          actor={actor}
          onActorChange={setActor}
          scope={scope}
          onScopeChange={(value) => setScope(value as AuditScopeFilter)}
          scopeOptions={SCOPE_OPTIONS}
          action={action}
          onActionChange={(value) => setAction(value as AuditActionFilter)}
          actionOptions={ACTION_OPTIONS}
          timeWindow={timeWindow}
          onTimeWindowChange={(value) => setTimeWindow(value as AuditWindowFilter)}
          timeWindowOptions={WINDOW_OPTIONS}
          onRefresh={refresh}
        />

        {error ? <FAWarningBanner title="设置审计页不可用" description={error} tone="down" /> : null}

        {isLoading ? <LoadingSkeleton variant="page" /> : (
          <div className="grid gap-4 xl:grid-cols-[minmax(320px,1.1fr)_minmax(380px,0.9fr)]">
            <SettingsAuditEventList
              entries={entries}
              selectedAuditId={selectedEntry?.auditId ?? null}
              onSelect={setSelectedAuditId}
              emptyKind={error ? "unread" : scope === "all" && action === "all" && !actor.trim() && !settingKey.trim() && !query.trim() && timeWindow === "all" ? "ledger" : "filtered"}
            />

            <SettingsAuditEventDetail
              entry={selectedEntry}
              rollingBackAuditId={rollingBackAuditId}
              onRollback={(entry) => void handleRollback(entry)}
            />
          </div>
        )}
      </div>
    </div>
  );
}

export default SettingsAuditPage;
