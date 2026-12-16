import type { ResearchWorkbench, WorkbenchSelection } from '@/types/research-workbench';
import type { useResearchWorkbenchVersions } from '@/hooks/useResearchWorkbenchVersions';
import { groupedViewOptions, versionSelection, viewSelection } from './deliveryNavigation';
import { researchTime } from '@/components/gold-workspace/goldPresentation';

export function ResearchVersions({ read, selected, onSelect }: {
  read: ReturnType<typeof useResearchWorkbenchVersions>; selected?: string | null; onSelect: (selection: WorkbenchSelection) => void;
}) {
  const latest = read.data?.items[0];
  return <div className="research-version-control">
    <label className="fa-label">已存版本 <select aria-label="已存研究版本" value={selected ?? ''} disabled={!read.data?.items.length || read.closed}
      onChange={event => { const version = read.data?.items.find(v => v.result_id === event.target.value); if (version) onSelect(versionSelection(version)); }}>
      <option value="" disabled>选择已存研究</option>
      {selected && !read.data?.items.some(v => v.result_id === selected) ? <option value={selected} disabled>当前版本（未列入最近记录）</option> : null}
      {read.data?.items.map(v => <option key={v.result_id} value={v.result_id}>{v.label} · {researchTime(v.produced_at)}</option>)}
    </select></label>
    {latest && latest.result_id !== selected ? <button type="button" className="gold-text-button"
      disabled={read.loading || Boolean(read.error) || read.closed}
      onClick={() => onSelect(versionSelection(latest))}>查看最新已保存研究</button> : null}
    <span className="fa-muted-text" role="status">{read.loading ? '正在读取已存版本…' : read.error ? read.closed ? '版本目录身份冲突，已关闭' : read.data ? '版本目录读取失败，保留记录待核验' : '版本目录暂不可用' : !read.data?.items.length ? '暂无已存版本' : read.data.status === 'partial' ? '部分版本不可用，仅列出通过校验的版本' : '最近30版以内 · 仅已存研究'}</span>
    {!read.loading ? <button type="button" className="gold-text-button" onClick={read.refetch}>重读版本</button> : null}
  </div>;
}
export function ResearchViewGroup({ data, dimension, disabled, onSelect }: {
  data: ResearchWorkbench | null; dimension: 'horizon' | 'scenario'; disabled: boolean; onSelect: (selection: WorkbenchSelection) => void;
}) {
  const delivery = data?.delivery;
  const options = delivery ? groupedViewOptions(delivery, dimension) : [];
  const name = dimension === 'horizon' ? '研究期限' : '研究情景';
  return <div className={dimension === 'horizon' ? 'research-period-switch' : 'research-scenario-switch'} aria-label={name}>
    {dimension === 'scenario' ? <span>{name}</span> : null}
    <div className={dimension === 'scenario' ? 'research-scenario-options' : 'research-horizon-options'}>{options.length ? options.map(option => <button type="button" key={JSON.stringify(option.key)} aria-pressed={option.selected}
      disabled={disabled || !option.target || option.selected} title={!option.target ? '当前分组下无对应的已存视角' : option.target.label}
      onClick={() => { const next = data && option.target ? viewSelection(data, option.target) : null; if (next) onSelect(next); }}>{option.label}</button>)
      : <button type="button" disabled>{dimension === 'horizon' ? '期限未声明' : '情景未声明'}</button>}</div>
    {dimension === 'scenario' && delivery && delivery.views.length > 1 ? <details className="research-view-options"><summary>已存视角⌄</summary><label className="fa-label">已存视角 <select aria-label="已存研究视角" value={delivery.selected_view_id} disabled={disabled}
      onChange={event => { const view = delivery.views.find(v => v.view_id === event.target.value); const next = data && view ? viewSelection(data, view) : null; if (next) onSelect(next); }}>
      {delivery.views.map(view => <option key={view.view_id} value={view.view_id}>{view.label}</option>)}
    </select></label></details> : null}
  </div>;
}
