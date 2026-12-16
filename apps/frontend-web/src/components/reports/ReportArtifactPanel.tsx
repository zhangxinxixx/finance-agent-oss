import { FAEmptyState } from '@/components/shared/FAEmptyState';
import { EvidenceRecordActions } from '@/components/shared/EvidenceRecordActions';
import { MarkdownViewer } from '@/components/reports/MarkdownViewer';
import { ResearchDetails } from '@/components/shared/ResearchDetails';
import { researchTime } from '@/components/gold-workspace/goldPresentation';
import { structuredResearch } from '@/lib/researchReading';
import { useMemo, useState } from 'react';
import type { ReportArtifactContentView } from '@/types/reports';

const DANGEROUS_URL = /^(?:\s|[\u0000-\u001f])*javascript:/i;

function parseDetachedHtml(content: string): Document | null {
  if (typeof DOMParser === 'undefined') return null;
  return new DOMParser().parseFromString(content, 'text/html');
}

/** Detached display copy. Strips active content and leaves report text, tables, and figures intact. */
export function htmlDisplayDocument(content: string): string {
  const parsed = parseDetachedHtml(content);
  if (!parsed) return '';

  parsed.querySelectorAll('script,noscript,iframe,object,embed,meta[http-equiv="refresh"]').forEach((node) => node.remove());
  parsed.querySelectorAll('*').forEach((element) => {
    for (const attribute of Array.from(element.attributes)) {
      if (/^on/i.test(attribute.name)) {
        element.removeAttribute(attribute.name);
      } else if (['href', 'src', 'xlink:href', 'action', 'formaction'].includes(attribute.name) && DANGEROUS_URL.test(attribute.value)) {
        element.removeAttribute(attribute.name);
      }
    }
  });
  const readerStyle = parsed.createElement('style');
  readerStyle.textContent = ':root body > main { box-sizing: border-box; width: 100%; max-width: none; min-width: 0; }';
  parsed.head.append(readerStyle);
  return parsed.documentElement.outerHTML;
}

function periodEvidence(record: unknown): string | null {
  if (!record || typeof record !== 'object' || !('report_id' in record) || typeof record.report_id !== 'string'
      || !/^(gold_close_review|gold_macro_weekly):/.test(record.report_id)
      || !('generation' in record) || !record.generation || typeof record.generation !== 'object'
      || !('source_refs' in record) || !Array.isArray(record.source_refs)) return null;
  const generation = record.generation;
  if (!('market_close' in generation) || !('analysis_cutoff' in generation)) return null;
  const rows = [
    '## 本版时间与来源',
    '',
    '现货收盘 **' + researchTime(generation.market_close) + '**，研究截至 **' + researchTime(generation.analysis_cutoff) + '**。',
  ];
  if ('model' in record && typeof record.model === 'string'
      && 'reasoning_effort' in record && typeof record.reasoning_effort === 'string') {
    rows.push('', '生成模型 ' + record.model + ' · ' + record.reasoning_effort);
  }
  rows.push('', '| 资料 | 观察期或发布时点 | 获取时间 |', '|---|---|---|');
  for (const ref of record.source_refs) {
    if (!ref || typeof ref.source_name !== 'string') continue;
    const at = ref.captured_at ? researchTime(ref.captured_at) : ref.data_date ?? ref.observation_date;
    const retrieved = ref.retrieved_at ? researchTime(ref.retrieved_at) : null;
    const cells = [ref.source_name, at, retrieved].map(value =>
      typeof value === 'string' ? value.replace(/[|\r\n]/g, ' ') : '—');
    rows.push('| ' + cells.join(' | ') + ' |');
  }
  return rows.join('\n');
}

function readEvidence(content: string) {
  let record: unknown;
  try {
    record = JSON.parse(content);
  } catch {
    return null;
  }
  const refs = record && typeof record === 'object' && 'source_refs' in record ? record.source_refs : null;
  const period = periodEvidence(record);
  return { record, reading: period ?? structuredResearch(record), full: !!period, count: Array.isArray(refs) ? refs.length : null };
}

function useCopyText(content: string, success: string, failure: string) {
  const [feedback, setFeedback] = useState('');
  const [copying, setCopying] = useState(false);

  async function copy() {
    if (copying) return;
    setCopying(true);
    setFeedback('');
    try {
      await navigator.clipboard.writeText(content);
      setFeedback(success);
    } catch {
      setFeedback(failure);
    } finally {
      setCopying(false);
    }
  }

  return { copy, copying, feedback };
}

function RawArtifactActions({ label, content, sourceEndpoint }: { label: string; content: string; sourceEndpoint?: string }) {
  const { copy, copying, feedback } = useCopyText(content, '原文已复制。', '复制失败，请确认浏览器允许访问剪贴板后重试。');

  return (
    <div className="space-y-2" role="group" aria-label={label}>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={copying}
          onClick={copy}
          className="v338-reader-tool"
        >
          {copying ? '正在复制…' : '复制原文'}
        </button>
        {sourceEndpoint ? (
          <a className="v338-text-link" href={sourceEndpoint} target="_blank" rel="noreferrer">
            打开原始来源
          </a>
        ) : null}
      </div>
      <p className="fa-muted-text" role="status" aria-live="polite" aria-atomic="true">{feedback}</p>
    </div>
  );
}

function HtmlVisualPreview({ content, sourceEndpoint }: { content: string; sourceEndpoint?: string }) {
  const safe = htmlDisplayDocument(content);
  const canFrame = safe.length > 0 && typeof document !== 'undefined';
  const frameHeight = Math.min(2200, Math.max(680, Math.ceil(safe.length / 2.5)));
  return (
    <div className="v338-reader-html">
      {canFrame ? (
        <iframe title="可视稿预览" sandbox="" srcDoc={safe} style={{ height: frameHeight }} className="v338-reader-html-frame" />
      ) : (
        <p className="fa-muted-text">图表预览暂不可用，可打开原文查看。</p>
      )}
      <RawArtifactActions label="原始 HTML" content={content} sourceEndpoint={sourceEndpoint} />
    </div>
  );
}

const RESEARCH_MARK = '<!--research-->';

export function cmeReaderBrief(content: string): string | null {
  const firstChapter = content.split(/^##\s+[^\n]+$/m)[1] ?? '';
  const lines = firstChapter.split(/\r?\n/).map(line => line.trim().replace(/^-\s+/, ''));
  const briefs = ['盘面', '持仓变化', '上方确认', '下方确认'].map(label =>
    lines.find(line => line.startsWith(`**${label}**`) && line.slice(label.length + 4).trim().length > 0));
  return briefs.every(Boolean) ? briefs.join('\n\n') : null;
}

export function cmeReaderParts(brief: string | null | undefined): { opening: string | null; research: string | null } {
  if (!brief?.trim()) return { opening: null, research: null };
  const at = brief.indexOf(RESEARCH_MARK);
  if (at < 0) return { opening: brief, research: null };
  const opening = brief.slice(0, at).trim();
  const research = brief.slice(at + RESEARCH_MARK.length).trim();
  return { opening: opening || null, research: research || null };
}

function downloadMarkdown({ content, label }: ReportArtifactContentView) {
  const heading = /^[ \t]{0,3}#{1,6}[ \t]+(.+)$/m.exec(content)?.[1].trim();
  const name = (heading || label)
    .replace(/[\\/:*?"<>|\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ').trim().slice(0, 80).replace(/^\.+|[. ]+$/g, '');
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob([content], { type: 'text/markdown;charset=utf-8' }));
  link.href = url;
  link.download = `${name || 'report'}.md`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function MarkdownActions({ tab }: { tab: ReportArtifactContentView }) {
  const { copy, copying, feedback } = useCopyText(tab.content, '全文已复制。', '复制失败，可导出 Markdown。');
  return <>
    <span role="status" className="fa-muted-text order-first">{feedback}</span>
    <button type="button" className="v338-reader-tool" disabled={copying} onClick={copy}>
      {copying ? '正在复制…' : '复制全文'}
    </button>
    <button type="button" className="v338-reader-tool" onClick={() => downloadMarkdown(tab)}>导出 Markdown</button>
  </>;
}

export function ReportArtifactPanel({ tab, readerBrief, articleTitle, showingOriginal, onToggleOriginal }: {
  tab: ReportArtifactContentView | null;
  readerBrief?: string | null;
  articleTitle?: string;
  showingOriginal?: boolean;
  onToggleOriginal?: () => void;
}) {
  const { opening, research } = cmeReaderParts(readerBrief);
  const [preferConcise, setPreferConcise] = useState(Boolean(opening));
  const evidence = useMemo(() => tab?.available && tab.format === 'json' ? readEvidence(tab.content) : null, [tab]);
  if (!tab?.available) return <FAEmptyState title="当前内容暂不可展示" description="本报告尚无可用研究正文。" />;
  if (tab.format === 'json' && !evidence) return <FAEmptyState title="证据包格式无法识别" description="无法核对本版证据，请返回正文查看其他可读资料。" />;
  let content = evidence?.reading ?? tab.content;
  const markdownFull = evidence?.full || (tab.format === 'markdown' && (!preferConcise || Boolean(opening)));
  if (articleTitle && content.startsWith('# ' + articleTitle + '\n')) {
    content = content.slice(content.indexOf('\n') + 1).trimStart();
  }
  if (tab.format === 'markdown' && preferConcise && opening) content = opening;
  else if (tab.format === 'markdown' && !preferConcise && research) content = research;
  return <section className="v338-reader-sheet min-w-0">
    {tab.format === 'html' ? <HtmlVisualPreview content={tab.content} sourceEndpoint={tab.source_endpoint} /> : <>
      {tab.format === 'markdown' ? (
        <div className="v338-reader-sheet-tools flex-wrap items-center gap-2" role="group" aria-label="正文工具">
          <button type="button" className="v338-reader-tool" aria-pressed={preferConcise} onClick={() => setPreferConcise((value) => !value)}>
            {preferConcise ? '完整正文' : readerBrief ? '看要点' : '精简摘要'}
          </button>
          {onToggleOriginal && (
            <button type="button" className="v338-reader-tool" onClick={onToggleOriginal}>
              {showingOriginal ? '返回阅读版' : '查看归档原文'}
            </button>
          )}
          {tab.content.trim() && <MarkdownActions key={tab.key} tab={tab} />}
        </div>
      ) : null}
      <MarkdownViewer readingMode={markdownFull ? 'full' : 'concise'} content={content} assetBaseUrl={tab.asset_base_url ?? undefined} assetVersion={tab.path ?? undefined} />
    </>}
    <ResearchDetails label={evidence ? "查看证据包摘要" : "查看原始报告"}>
      {tab.format === 'html' ? (
        <p className="fa-muted-text">上方预览保留图表、SVG 与表格，并去掉脚本、内嵌框架和 javascript 链接。完整未改 HTML 可复制，页面不改原文。</p>
      ) : evidence ? (
        <>
          {evidence.count !== null && <p className="fa-muted-text">这份证据包包含 {evidence.count} 条引用。</p>}
          <EvidenceRecordActions label="证据包" record={evidence.record} />
        </>
      ) : <RawArtifactActions label="原始 Markdown" content={tab.originalContent ?? tab.content} sourceEndpoint={tab.source_endpoint} />}
    </ResearchDetails>
  </section>;
}
