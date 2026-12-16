import { useEffect, useRef, useState } from 'react';
import { MarkdownViewer } from '@/components/reports/MarkdownViewer';
import { ResearchDetails } from '@/components/shared/ResearchDetails';
import { researchTime } from '@/components/gold-workspace/goldPresentation';
import type { ResearchWorkbench } from '@/types/research-workbench';

export async function verifyLegacyNarrative(data: ResearchWorkbench): Promise<boolean> {
  const source = data.legacy_source, body = source?.narrative;
  if (!source || !body || !data.identity || source.publish_allowed !== false
    || source.snapshot_payload_hash !== data.identity.content_hash
    || !source.agents.some(a => a.id === body.source_agent_id && a.payload_hash === body.source_payload_hash)) return false;
  const bytes = new TextEncoder().encode(body.markdown);
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), b => b.toString(16).padStart(2, '0')).join('');
  return hash === body.content_hash;
}

export function LegacyResearchNarrative({ data, disabled }: { data: ResearchWorkbench; disabled: boolean }) {
  const [open, setOpen] = useState(false), [verified, setVerified] = useState<boolean | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const body = data.legacy_source?.narrative;
  useEffect(() => {
    let cancelled = false;
    setVerified(null);
    verifyLegacyNarrative(data).then(ok => { if (!cancelled) setVerified(ok); }).catch(() => { if (!cancelled) setVerified(false); });
    return () => { cancelled = true; };
  }, [data]);
  useEffect(() => {
    if (!open || !dialog.current) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const node = dialog.current;
    node.showModal();
    return () => { node.close(); opener?.focus({ preventScroll: true }); };
  }, [open]);
  const download = () => {
    if (!body || verified !== true || disabled) return;
    const metadata = { snapshot_id: data.identity?.snapshot_id, run_id: data.identity?.run_id,
      source_agent_id: body.source_agent_id, source_payload_hash: body.source_payload_hash,
      body_content_hash: body.content_hash, source_kind: 'legacy_agent_narrative', publish_allowed: false };
    const href = URL.createObjectURL(new Blob([`<!-- research-source ${JSON.stringify(metadata).replace(/</g, '\\u003c')} -->\n\n${body.markdown}`], { type: 'text/markdown;charset=utf-8' }));
    const anchor = document.createElement('a'); anchor.href = href; anchor.download = 'archived-research.md'; anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(href), 1000);
  };
  return <>
    <button className="gold-secondary-button" type="button" disabled={disabled || verified !== true} onClick={download}>导出存档正文</button>
    <button className="gold-primary-button" type="button" disabled={disabled || verified !== true} onClick={() => setOpen(true)}>
      {verified === false ? '存档正文校验未通过' : verified === null ? '正在核验存档正文' : '阅读存档正文 →'}
    </button>
    {open && <dialog ref={dialog} className="research-fulltext-dialog" aria-labelledby="legacy-narrative-title"
      onCancel={event => { event.preventDefault(); setOpen(false); }}>
      <header><h2 id="legacy-narrative-title" className="fa-section-title">存档研究正文</h2>
        <button className="gold-secondary-button" type="button" autoFocus onClick={() => setOpen(false)}>返回原图表</button></header>
      <p className="fa-muted-text">研究截止 {researchTime(data.identity?.as_of)} · 已存候选研究，不代表当前判断或交易许可。</p>
      <p className="fa-muted-text">这里保留原研究 agent 的完整正文；与另行排版的报告文件分别核验。</p>
      <ResearchDetails label="来源与正文校验"><p>研究 {data.identity?.snapshot_id} · {data.identity?.run_id}</p>
        <p>来源 {body?.source_agent_id} · 正文 SHA256 {body?.content_hash}</p></ResearchDetails>
      {disabled ? <p role="status">资料正在重读或暂不可用，正文待重新核验。</p>
        : verified === true && body ? <article className="research-fulltext-article"><MarkdownViewer content={body.markdown} readingMode="full" /></article>
        : <p role="alert">正文校验未通过，内容已关闭。</p>}
    </dialog>}
  </>;
}
