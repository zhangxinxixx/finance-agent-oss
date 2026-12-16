import type { ReactNode } from 'react';
import { record } from '@/adapters/researchWorkbench';
import { researchTime } from '@/components/gold-workspace/goldPresentation';

export const text = (value: unknown): string | null => typeof value === 'string' && value.trim() ? value : null;
// Stored research prose and instrument names are text, not enum identifiers.
// React escapes these strings; preserve legitimate Latin symbols such as Brent.
export const savedText = (value: unknown, fallback = '资料暂缺') => text(value) ?? fallback;
export function passage(value: unknown): string | null {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (text(value)) return savedText(value);
  if (Array.isArray(value)) return value.map(passage).filter(Boolean).join('；') || null;
  const row = record(value);
  return text(row.value) || typeof row.value === 'number' ? passage(row.value) : text(row.judgment) ? savedText(row.judgment) : null;
}
export function first(row: Record<string, unknown>, keys: string[], fallback = '资料暂缺'): string {
  for (const key of keys) { const value = passage(row[key]); if (value) return value; }
  return fallback;
}
export function RecordDetails({ label = '来源、时点与原始记录', children }: { value?: unknown; label?: string; children?: ReactNode }) {
  return <details className="v322-record-details"><summary>{label}</summary><div className="v322-record-body">{children}</div></details>;
}
export function SectionHead({ title, note, aside }: { title: string; note?: string; aside?: ReactNode }) {
  return <header className="v322-section-head"><div><h2>{title}</h2>{note ? <p>{note}</p> : null}</div>{aside}</header>;
}
export function SavedContext({ data, stale = false }: { data: { generated_at: string | null; identity: { as_of: string | null } | null } | null; stale?: boolean }) {
  return <p className="v322-meta" role="note">{stale ? '上次记录 · 待重验；当前方向暂不展示。' : '已保存的研究解释。'} 研究截止 {researchTime(data?.identity?.as_of)} · 整理时点 {researchTime(data?.generated_at)}</p>;
}
