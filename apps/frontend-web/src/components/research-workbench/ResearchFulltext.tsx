import { MarkdownViewer } from '@/components/reports/MarkdownViewer';
import { ResearchDetails } from '@/components/shared/ResearchDetails';
import { researchTime } from '@/components/gold-workspace/goldPresentation';
import { useResearchWorkbenchFulltext } from '@/hooks/useResearchWorkbenchFulltext';
import type { ResearchWorkbench, WorkbenchFulltext, WorkbenchFulltextSelection } from '@/types/research-workbench';

export function fulltextSelection(data: ResearchWorkbench | null): WorkbenchFulltextSelection | null {
  const d = data?.delivery, id = data?.identity;
  return d?.fulltext.available && d.fulltext.content_hash && id?.run_id ? {
    resultId: d.result_id, viewId: d.selected_view_id, snapshotId: id.snapshot_id, runId: id.run_id,
    resultContentHash: d.content_hash, fulltextContentHash: d.fulltext.content_hash,
  } : null;
}
/** Preserve the stored body verbatim; metadata describes the body hash, not the download envelope. */
export function fulltextDownloadContent(data: WorkbenchFulltext, asOf: string | null): string {
  if (data.status !== 'available' || data.markdown === null) throw new Error('所选研究没有可导出的已存正文');
  const metadata = { ...data.identity, body_content_hash: data.content_hash, as_of: asOf,
    execution_allowed: false, boundary: '所选版本已存正文；来源和研究资格待独立核验，不代表交易许可。' };
  return `<!-- research-source ${JSON.stringify(metadata).replace(/</g, '\\u003c')} -->\n\n${data.markdown}`;
}
export function ResearchFulltext({ selection, asOf, disabled, unverified = false }: {
  selection: WorkbenchFulltextSelection | null; asOf: string | null; disabled: boolean; unverified?: boolean;
}) {
  const read = useResearchWorkbenchFulltext(selection, !disabled);
  const body = !disabled && !read.closed && read.data?.status === 'available' && read.data.markdown !== null ? read.data : null;
  function download(data: WorkbenchFulltext) {
    const href = URL.createObjectURL(new Blob([fulltextDownloadContent(data, asOf)], { type: 'text/markdown;charset=utf-8' }));
    const link = document.createElement('a'); link.href = href;
    link.download = `research-${data.identity.result_id.replace(/[^a-zA-Z0-9_-]/g, '_')}.md`;
    link.click(); window.setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
  return <section id="research-fulltext" className="gold-research-narrative" aria-label="分析正文">
    <header className="gold-section-header"><div><h2 className="fa-section-title">{read.data?.title ?? '分析正文'}</h2>
      <p className="fa-muted-text">{researchTime(asOf)}</p></div>
      {body ? <button type="button" className="gold-secondary-button" disabled={unverified || read.loading} onClick={() => download(body)}>导出正文</button> : null}
    </header>
    {read.error ? <p role="alert">{read.closed ? '正文身份或内容校验未通过。' : '正文读取失败。'}<button type="button" className="gold-text-button" onClick={read.refetch}>重新读取</button></p>
      : read.loading ? <p role="status">正在读取正文…</p>
      : !body ? <p className="fa-body-text">所选研究尚未保存正文。</p> : null}
    {body ? <article className="gold-research-narrative-body"><MarkdownViewer content={body.markdown!} readingMode="full" /></article> : null}
    {selection ? <ResearchDetails label="来源与版本"><p>研究 {selection.snapshotId} · {selection.runId}</p>
      <p>正文 SHA256：{selection.fulltextContentHash}</p></ResearchDetails> : null}
  </section>;
}
