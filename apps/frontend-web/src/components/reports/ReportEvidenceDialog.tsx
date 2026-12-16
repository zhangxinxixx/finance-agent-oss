import { useId, useMemo, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ChevronRight, X } from "lucide-react";
import { safeExternalUrl } from "@/adapters/pageDataBoundary.mjs";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { getStatusLabel, getStatusTone, type FAStatusTone } from "@/components/shared/statusMeta";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import type { ReportDetailView, ReportSourceRef } from "@/types/reports";
import "./ReportEvidenceDialog.css";

const GROUP_PAGE = 12;
const ROW_PAGE = 40;
const NORMAL_RECORDED = new Set(["available", "ok"]);

type StatusFilter = "all" | "abnormal" | "unrecorded";

interface Citation {
  index: number;
  sourceName: string;
  label: string | null;
  symbol: string | null;
  observationDate: string | null;
  dataDate: string | null;
  asOf: string | null;
  sourceUrl: string | null;
  recordedStatus: string | null;
}

interface CitationGroup {
  key: string;
  title: string;
  code: string | null;
  rows: Citation[];
  abnormal: number;
  unrecorded: number;
}

const FILTERS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "全部" },
  { value: "abnormal", label: "异常" },
  { value: "unrecorded", label: "未记录" },
];

function textOrNull(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function recordedKey(value: string | null): string | null {
  if (!value) return null;
  const key = value.toLowerCase();
  return key || null;
}

function statusPresentation(value: string | null): { key: string | null; label: string; tone: FAStatusTone; title?: string } {
  const key = recordedKey(value);
  if (!key) return { key: null, label: "未记录", tone: "dim" };
  if (key === "empty") return { key, label: "空", tone: "dim" };
  if (key === "rate_limited") return { key, label: "访问受限", tone: "warn" };
  if (key === "network_blocked") return { key, label: "网络阻断", tone: "down" };
  const known = getStatusLabel(key);
  const title = known === "状态待确认" && /^[a-z0-9_-]{1,40}$/.test(key) ? key : undefined;
  return { key, label: known, tone: getStatusTone(key), title };
}

function sourceHeading(name: string): { title: string; code: string | null } {
  if (!name) return { title: "来源未提供", code: null };
  const labeled = goldSourceLabel(name);
  const generic = labeled === "已关联依据记录" || labeled === "来源未提供";
  if (generic || labeled === name) return { title: name, code: null };
  return { title: labeled, code: name };
}

function readCitations(refs: ReportSourceRef[] | null | undefined): Citation[] {
  if (!Array.isArray(refs)) return [];
  return refs.flatMap((ref, index) => {
    if (!ref || typeof ref !== "object") return [];
    return [{
      index,
      sourceName: ref.source_ref === ref.source_id ? "" : textOrNull(ref.source_ref) ?? "",
      label: ref.label === ref.source_id ? null : textOrNull(ref.label),
      symbol: textOrNull(ref.symbol),
      observationDate: textOrNull(ref.observation_date),
      dataDate: textOrNull(ref.dataDate),
      asOf: textOrNull(ref.asOf) ?? textOrNull(ref.retrieved_at),
      sourceUrl: textOrNull(ref.source_url),
      recordedStatus: textOrNull(ref.recorded_status),
    }];
  });
}

function matchesStatus(value: string | null, filter: StatusFilter): boolean {
  const key = recordedKey(value);
  if (filter === "all") return true;
  if (filter === "unrecorded") return key == null;
  return key != null && !NORMAL_RECORDED.has(key);
}

function matchesQuery(row: Citation, needle: string): boolean {
  if (!needle) return true;
  const heading = sourceHeading(row.sourceName.trim());
  const fields = [
    row.sourceName,
    heading.title,
    heading.code,
    row.label,
    row.symbol,
    row.observationDate,
    row.dataDate,
    row.observationDate ? researchTime(row.observationDate) : null,
    row.dataDate ? researchTime(row.dataDate) : null,
  ];
  return fields.some((field) => field?.toLowerCase().includes(needle));
}

function groupCitations(rows: Citation[]): CitationGroup[] {
  const groups = new Map<string, CitationGroup>();
  for (const row of rows) {
    const key = row.sourceName;
    let group = groups.get(key);
    if (!group) {
      const heading = sourceHeading(key);
      group = { key, title: heading.title, code: heading.code, rows: [], abnormal: 0, unrecorded: 0 };
      groups.set(key, group);
    }
    group.rows.push(row);
    const status = recordedKey(row.recordedStatus);
    if (status == null) group.unrecorded += 1;
    else if (!NORMAL_RECORDED.has(status)) group.abnormal += 1;
  }
  // Retain every observation of a repeated link and put the newest dates first.
  for (const group of groups.values()) {
    group.rows.sort((a, b) => (b.observationDate || b.dataDate || "").localeCompare(a.observationDate || a.dataDate || ""));
  }
  return [...groups.values()];
}

function metricLabel(row: Citation): string {
  const label = row.label === row.sourceName && row.symbol ? null : row.label;
  const symbol = row.symbol;
  if (label && symbol && !label.toLowerCase().includes(symbol.toLowerCase())) return `${label} · ${symbol}`;
  return label || symbol || "未标注";
}

function dateLines(row: Citation): string[] {
  const observed = row.observationDate ? researchTime(row.observationDate) : null;
  const dataDate = row.dataDate ? researchTime(row.dataDate) : null;
  if (observed && dataDate && observed !== dataDate) return [`观测 ${observed}`, `数据 ${dataDate}`];
  if (observed || dataDate) return [observed ?? dataDate!];
  return ["日期未记录"];
}

function idText(value: string | null | undefined): string {
  const text = typeof value === "string" ? value.trim() : "";
  return text || "未记录";
}

function snapshotIdsOf(ids: string[] | null | undefined): string[] {
  if (!Array.isArray(ids)) return [];
  return ids.filter((id): id is string => typeof id === "string" && id.trim().length > 0);
}

function EvidenceBody({ data, retained }: { data: ReportDetailView; retained: boolean }) {
  const searchId = useId();
  const filterName = useId();
  const hintId = useId();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [groupLimit, setGroupLimit] = useState(GROUP_PAGE);
  const [expanded, setExpanded] = useState<Map<string, number>>(new Map());
  const citations = useMemo(() => readCitations(data.source_refs), [data.source_refs]);
  const needle = query.trim().toLowerCase();
  const filtered = useMemo(
    () => citations.filter((row) => matchesStatus(row.recordedStatus, filter) && matchesQuery(row, needle)),
    [citations, filter, needle],
  );
  const groups = useMemo(() => groupCitations(filtered), [filtered]);
  const firstMatch = needle || filter !== "all" ? groups[0]?.key : undefined;

  function resetResults() {
    setGroupLimit(GROUP_PAGE);
    setExpanded(new Map());
  }

  const total = citations.length;
  const visibleGroups = groups.slice(0, groupLimit);
  const snapshotIds = snapshotIdsOf(data.meta.input_snapshot_ids);
  const fields = [
    { label: "报告 ID", value: idText(data.report_id) },
    { label: "快照 ID", value: idText(data.meta.snapshot_id) },
    { label: "运行 ID", value: idText(data.meta.run_id) },
    { label: "截止时间", value: researchTime(data.meta.asOf) },
    { label: "生成时间", value: researchTime(data.meta.generated_at) },
  ];

  function showRows(key: string, count: number) {
    setExpanded(current => new Map(current).set(key, count));
  }

  return (
    <>
      <div className="v338-dialog-head">
        <div className="report-evidence-dialog__heading">
          <Dialog.Title className="v338-dialog-title">本版依据</Dialog.Title>
          <Dialog.Description className="report-evidence-dialog__note">
            按来源名归组，组内按观测日从新到旧排列。同一链接可有多条记录，引用数量不能证明所有结论。
          </Dialog.Description>
        </div>
        <Dialog.Close className="report-evidence-dialog__close" aria-label="关闭本版依据">
          <X size={15} aria-hidden="true" />
        </Dialog.Close>
      </div>
      <div className="v338-dialog-body">
        {retained ? <p className="report-evidence-dialog__retained-note" role="note">上次读取。这是此前成功读到的登记引用。</p> : null}
        <dl className="report-evidence-dialog__identity">
          {fields.map((field) => (
            <div key={field.label} className="report-evidence-dialog__field">
              <dt>{field.label}</dt>
              <dd className="report-evidence-dialog__id">{field.value}</dd>
            </div>
          ))}
        </dl>
        {snapshotIds.length > 0 ? (
          <details className="report-evidence-dialog__fold">
            <summary>
              输入快照
              <span className="report-evidence-dialog__stat">{snapshotIds.length}</span>
            </summary>
            <ol>
              {snapshotIds.map((id, index) => (
                <li key={`${index}-${id}`} className="report-evidence-dialog__id">{id}</li>
              ))}
            </ol>
          </details>
        ) : <p className="report-evidence-dialog__note">输入快照未记录</p>}
        <div className="report-evidence-dialog__tools">
          <label className="report-evidence-dialog__search" htmlFor={searchId}>
            <span>搜索来源、指标或观测日</span>
            <input
              id={searchId}
              type="search"
              value={query}
              placeholder="例如 DFII10 或 2026-12-11"
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => { setQuery(event.target.value); resetResults(); }}
              onKeyDown={(event) => {
                if (event.key === "Enter") event.preventDefault();
              }}
            />
          </label>
          <fieldset className="report-evidence-dialog__filters" aria-describedby={hintId}>
            <legend>记录状态</legend>
            {FILTERS.map((item) => (
              <label key={item.value}>
                <input
                  type="radio"
                  name={filterName}
                  value={item.value}
                  checked={filter === item.value}
                  onChange={() => { setFilter(item.value); resetResults(); }}
                />
                {item.label}
              </label>
            ))}
          </fieldset>
        </div>
        <p id={hintId} className="report-evidence-dialog__hint">
          异常包括部分可用、数据过期、不可用、空、访问受限和网络阻断。未记录表示这条引用没有状态。
        </p>
        {total === 0 ? (
          <p role="status" className="report-evidence-dialog__summary">本版没有登记引用。</p>
        ) : filtered.length === 0 ? (
          <p role="status" className="report-evidence-dialog__summary">没有符合当前条件的引用。登记总数仍是 {total} 条。</p>
        ) : (
          <>
            <p role="status" className="report-evidence-dialog__summary">
              {`登记 ${total} 条引用`}
              {filtered.length !== total ? ` · 当前 ${filtered.length} 条` : ""}
              {` · ${visibleGroups.length} / ${groups.length} 个来源名`}
            </p>
            <div className="report-evidence-dialog__groups">
              {visibleGroups.map((group) => {
                const limit = expanded.get(group.key) ?? (group.key === firstMatch ? ROW_PAGE : 0);
                const shown = group.rows.slice(0, limit);
                return (
                  <section key={`source:${group.key}`} className="report-evidence-dialog__group">
                    <h3>
                      <button
                        type="button"
                        className="report-evidence-dialog__group-toggle"
                        aria-expanded={limit > 0}
                        onClick={() => showRows(group.key, limit ? 0 : ROW_PAGE)}
                      >
                        <ChevronRight size={14} aria-hidden="true" className="report-evidence-dialog__chevron" />
                        <span className="report-evidence-dialog__group-title">{group.title}</span>
                        {group.code ? <code className="report-evidence-dialog__code">{group.code}</code> : null}
                        <span className="report-evidence-dialog__group-meta">
                          {filter === "all" && group.abnormal > 0 ? (
                            <span className="report-evidence-dialog__stat" data-kind="abnormal">异常 {group.abnormal}</span>
                          ) : null}
                          {filter === "all" && group.unrecorded > 0 ? (
                            <span className="report-evidence-dialog__stat" data-kind="unrecorded">未记录 {group.unrecorded}</span>
                          ) : null}
                          <span className="report-evidence-dialog__stat">{group.rows.length} 条引用</span>
                        </span>
                      </button>
                    </h3>
                    {limit > 0 ? (
                      <>
                        <div className="report-evidence-dialog__table-wrap">
                          <table aria-label={`${group.title} 登记引用`}>
                            <thead>
                              <tr>
                                <th scope="col">指标</th>
                                <th scope="col">日期</th>
                                <th scope="col">采集时间</th>
                                <th scope="col">状态</th>
                                <th scope="col">外部来源</th>
                              </tr>
                            </thead>
                            <tbody>
                              {shown.map((row) => {
                                const status = statusPresentation(row.recordedStatus);
                                const url = safeExternalUrl(row.sourceUrl);
                                return (
                                  <tr key={row.index}>
                                    <td>{metricLabel(row)}</td>
                                    <td>
                                      <span className="report-evidence-dialog__date">
                                        {dateLines(row).map((line) => <span key={line}>{line}</span>)}
                                      </span>
                                    </td>
                                    <td>{researchTime(row.asOf)}</td>
                                    <td>
                                      <FAStatusPill tone={status.tone} dot={false} title={status.title}>{status.label}</FAStatusPill>
                                    </td>
                                    <td>
                                      {url ? (
                                        <a href={url} target="_blank" rel="noreferrer noopener" title={url}>
                                          {new URL(url).host}
                                          <span className="sr-only">（新窗口）</span>
                                        </a>
                                      ) : <span className="report-evidence-dialog__muted">无外部链接</span>}
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                        {group.rows.length > shown.length ? (
                          <button type="button" className="v338-reader-tool" onClick={() => showRows(group.key, limit + ROW_PAGE)}>
                            {`查看更多，剩余 ${group.rows.length - shown.length}`}
                          </button>
                        ) : null}
                      </>
                    ) : null}
                  </section>
                );
              })}
            </div>
            {groups.length > visibleGroups.length ? (
              <button type="button" className="v338-reader-tool" onClick={() => setGroupLimit((current) => current + GROUP_PAGE)}>
                {`查看更多来源，剩余 ${groups.length - visibleGroups.length}`}
              </button>
            ) : null}
          </>
        )}
      </div>
    </>
  );
}

export function ReportEvidenceDialog({ data, retained = false }: { data: ReportDetailView; retained?: boolean }) {
  const [open, setOpen] = useState(false);
  const citationCount = Array.isArray(data.source_refs) ? data.source_refs.length : 0;
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="v338-reader-tool report-evidence-dialog__trigger">
        本版依据
        <span className="report-evidence-dialog__count" title={`登记引用 ${citationCount} 条`}>
          {citationCount}
          <span className="sr-only">条引用</span>
        </span>
        {retained ? <span className="report-evidence-dialog__retained">上次读取</span> : null}
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="v338-dialog-overlay" />
        <Dialog.Content className="v338-dialog-content report-evidence-dialog">
          {open ? <EvidenceBody key={data.report_id} data={data} retained={retained} /> : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
