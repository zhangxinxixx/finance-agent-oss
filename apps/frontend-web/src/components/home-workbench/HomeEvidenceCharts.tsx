import { useState } from 'react';
import { scaleLinear, visualDomain } from '@/components/charts/AnalysisChart';
import { validResearchTimestamp } from '@/adapters/researchEvidence';
import type { MarketMonitorHistoryPoint } from '@/adapters/marketMonitor';
import type { WorkbenchEvidenceState, WorkbenchFedWatchSnapshot } from '@/hooks/useWorkbenchEvidence';
import type { GoldWorkspace } from '@/types/gold-workspace';
import { cmeNearbyPriceWindow } from '@/components/gold-workspace/WorkbenchEvidenceCharts';
import { goldNumber, factChange, factStatus } from '@/components/gold-workspace/GoldEvidenceMatrix';
import { goldSourceLabel, researchDate, researchTime, researchQuality } from '@/components/gold-workspace/goldPresentation';
import { holdingsPoints } from '@/components/gold-workspace/GoldHoldingsHistory';
import { WorkbenchLiquidity } from '@/components/gold-workspace/WorkbenchLiquidity';

export const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
export const unitLabel = (unit: string) => ({ tonnes: '吨', contracts: '手', index: '点', percent: '%', B: '十亿美元', 'USD/oz': '美元/盎司' }[unit] ?? unit);
export const display = (value: number | null | undefined, digits = 2) => finite(value) ? goldNumber(value, digits) : '—';
const date = (value: string | null | undefined) => researchDate(value) ?? (validResearchTimestamp(value) ? researchTime(value).slice(0, 10) : '时间待核验');
export function EvidenceGap({ loading, error, label, retry }: { loading?: boolean; error?: Error | null; label: string; retry?: () => void }) {
  return <p className="home-evidence-gap" role="status">{loading ? `${label}读取中` : error ? `${label}读取失败` : `${label}暂缺`}{retry ? <> · <button type="button" onClick={retry}>重新读取</button></> : null}</p>;
}

// Presentation of two saved observation dates. Missing tenors break the line;
// spreads are supplied by the read model, never calculated from the curves.
const TENORS = [ ['US03M', '3M'], ['US02Y', '2Y'], ['US05Y', '5Y'], ['US10Y', '10Y'], ['US30Y', '30Y'] ] as const;
const SPREADS = [ ['YIELD_SPREAD_2Y_3M', '2Y − 3M'], ['YIELD_SPREAD_10Y_2Y', '10Y − 2Y'], ['YIELD_SPREAD_30Y_10Y', '30Y − 10Y'] ] as const;
type CurvePoint = { value: number | null; observed: string | null; source: string | null };
export function HomeRates({ workspace, source, retry, loading, error }: { workspace: GoldWorkspace | null; source: WorkbenchEvidenceState['history']; retry: () => void; loading: boolean; error: Error | null }) {
  const history = source.data;
  const qualified = (key: string) => {
    const s = history?.series_sources?.[key];
    return Boolean(s?.source && ['%', 'percent'].includes(s.unit));
  };
  const rows = (history?.normalization_errors?.length ? [] : history?.series ?? []).filter(row => researchDate(row.date) && TENORS.some(([key]) => qualified(key) && finite(row[key])))
    .slice().sort((a, b) => a.date.localeCompare(b.date));
  const latest = rows[rows.length - 1];
  const prior = rows.slice(0, -1).reverse().find(row => row.date !== latest?.date);
  const saved = (row: MarketMonitorHistoryPoint): CurvePoint[] => TENORS.map(([key]) => ({ value: qualified(key) && finite(row[key]) ? row[key]! : null, observed: row.date, source: history?.series_sources?.[key]?.source ?? null }));
  const facts = TENORS.map(([key]) => workspace?.factors.find(f => f.key === key));
  const current = latest ? saved(latest) : facts.map(f => ({ value: f && finite(f.value) && ['%', 'percent'].includes(f.unit) ? f.value : null, observed: f?.observed_at ?? null, source: f?.source ?? null }));
  const curves = [current, ...(prior ? [saved(prior)] : [])];
  const domain = visualDomain(curves.flatMap(c => c.map(p => p.value)));
  const x = (i: number) => scaleLinear(i, [0, TENORS.length - 1], [48, 400]);
  const y = (v: number) => scaleLinear(v, domain, [118, 28]);
  const hasPoints = current.some(p => finite(p.value));
  // Only adjacent valid tenors on exactly the same observation date connect.
  function segments(points: CurvePoint[]) {
    const result: number[][] = []; let segment: number[] = [];
    points.forEach((p, i) => {
      const day = date(p.observed);
      if (!finite(p.value) || day === '时间待核验') { if (segment.length) result.push(segment); segment = []; return; }
      if (segment.length && date(points[segment[0]].observed) !== day) { result.push(segment); segment = []; }
      segment.push(i);
    });
    if (segment.length) result.push(segment);
    return result;
  }
  return <>
    <div className="home-chart-legend"><span><i />{latest ? date(latest.date) : '最新披露 · 各自日期'}</span><span className="is-prior"><i />{prior ? date(prior.date) : '前期曲线暂缺'}</span></div>
    {hasPoints ? <svg className="home-chart" viewBox="0 0 420 150" role="img" aria-label="两期美债期限曲线 · 缺失不补点">
      {[0, 1, 2, 3].map(i => { const value = scaleLinear(i, [0, 3], domain); return <g key={i}><line x1="48" x2="400" y1={y(value)} y2={y(value)} /><text x="40" y={y(value) + 4} textAnchor="end">{display(value)}</text></g>; })}
      <text x="48" y="16">%</text>
      {TENORS.map(([, label], i) => <text key={label} x={x(i)} y="143" textAnchor={i === 0 ? "start" : i === TENORS.length - 1 ? "end" : "middle"}>{label}</text>)}
      {curves.map((points, ci) => <g key={ci} className={ci ? 'home-curve-prior' : 'home-curve-current'}>
        {segments(points).filter(s => s.length > 1).map((s, i) => <polyline key={i} points={s.map(i => `${x(i)},${y(points[i].value!)}`).join(' ')} />)}
        {points.map((p, i) => finite(p.value) ? <circle key={i} cx={x(i)} cy={y(p.value)} r="3.2" tabIndex={0}><title>{`${TENORS[i][1]} ${display(p.value)}% · ${date(p.observed)} · 来源 ${goldSourceLabel(p.source)}`}</title></circle> : null)}
      </g>)}
    </svg> : <EvidenceGap loading={source.isLoading || loading} error={source.error ?? error} label="收益率曲线" retry={retry} />}
    {hasPoints && (source.error || source.isLoading) ? <p className="home-inline-note">{source.error ? '历史刷新失败 · 保留上次读数' : '历史刷新中 · 保留上次读数'}</p> : null}
    <div className="home-mini-metrics">{SPREADS.map(([key, label]) => {
      const f = workspace?.factors.find(f => f.key === key && f.unit === 'bp');
      const hs = history?.series_sources?.[key];
      const value = f?.value ?? (hs?.unit === 'bp' && hs.source && latest ? latest[key] : null);
      return <div key={key}><span>{label}</span><strong>{display(value, 0)} <small>bp</small></strong><small>{f ? `${date(f.observed_at)} · ${factStatus[f.status]}` : finite(value) ? date(latest?.date) : '缺少已存利差'}</small></div>;
    })}</div>
  </>;
}

// Same-meeting historical snapshots use the existing 1D/1W tolerance and an
// explicit 1M window. This selects saved records; it never derives probabilities.
export function policySnapshots(source: WorkbenchEvidenceState['fedwatch']) {
  const latest = source.data;
  const meeting = latest?.next_meeting?.meeting_date;
  const used = new Set<string>();
  return ([['当前', 0], ['前一日', 1], ['前一周', 7], ['前一月', 30]] as const).map(([label, days]) => {
    let snapshot: WorkbenchFedWatchSnapshot | null = days === 0 ? latest : null;
    if (days && latest && validResearchTimestamp(latest.as_of) && researchDate(meeting)) {
      const target = Date.parse(latest.as_of!) - days * 86400000;
      const candidates = (source.history.data ?? []).filter(s => validResearchTimestamp(s.as_of) && Date.parse(s.as_of!) < Date.parse(latest.as_of!) && !used.has(s.snapshot_id ?? s.as_of!) && s.meetings.some(m => m.meeting_date === meeting))
        .slice().sort((a, b) => Math.abs(Date.parse(a.as_of!) - target) - Math.abs(Date.parse(b.as_of!) - target));
      const candidate = candidates[0];
      if (candidate && Math.abs(Date.parse(candidate.as_of!) - target) <= (days === 1 ? 18 : 36) * 3600000) snapshot = candidate;
    }
    if (snapshot) used.add(snapshot.snapshot_id ?? snapshot.as_of ?? '');
    const m = researchDate(meeting) ? snapshot?.meetings.find(m => m.meeting_date === meeting) : null;
    const values = [m?.prob_below_current_target, m?.prob_at_current_target, m?.prob_above_current_target];
    const ready = values.every(v => finite(v) && v >= 0 && v <= 1);
    const total = ready ? values.reduce<number>((sum, v) => sum + v!, 0) : null;
    return { label, snapshot, meeting, values, total, ready: ready && total! <= 1.001 };
  });
}
export function HomePolicy({ source, retry }: { source: WorkbenchEvidenceState['fedwatch']; retry: () => void }) {
  const snapshots = policySnapshots(source);
  const hasData = snapshots.some(s => s.ready);
  return <>
    <div className="home-chart-legend"><span><i />等于当前区间</span><span className="is-purple"><i />高于</span><span className="is-below"><i />低于</span></div>
    {hasData ? <svg className="home-chart" viewBox="0 0 420 150" role="img" aria-label="同次会议四时点政策概率堆叠条">
      {snapshots.map(({ label, snapshot, values, ready, total }, i) => {
        const top = 12 + i * 29.5;
        // The saved below/at/above aggregates are never inferred from bins or
        // renamed to single-meeting cut/hold/hike odds. Incomplete sums keep gaps.
        const order = [1, 2, 0]; let left = 62;
        return <g key={label}><text x="0" y={top + 16}>{label}</text>{ready ? <>
          <rect x="62" y={top} width="312" height="22" rx="2" className="home-policy-gap" />
          {order.map(index => { const width = values[index]! * 312; const start = left; left += width; return <g key={index}><rect x={start} y={top} width={width} height="22" rx="2" className={`home-policy-${index}`}><title>{`${label} · ${researchTime(snapshot?.as_of)} · ${['低于', '等于', '高于'][index]}当前基准区间 ${display(values[index]! * 100, 1)}%；合计 ${display(total! * 100, 1)}%`}</title></rect>{index !== 2 && width >= 38 ? <text x={start + width / 2} y={top + 16} textAnchor="middle" className="home-policy-value">{display(values[index]! * 100, 0)}%</text> : null}</g>; })}
          <text x="416" y={top + 16} textAnchor="end">{total! < .999 ? '有缺口' : `${display(values[2]! * 100, 0)}%`}</text>
        </> : <text x="62" y={top + 16}>概率汇总待核验</text>}</g>;
      })}<text x="62" y="148">同一会议 · 各快照独立基准</text>
    </svg> : <EvidenceGap label="政策概率" loading={source.isLoading} error={source.error} retry={retry} />}
    {(source.error || source.history.error || source.isLoading || source.history.isLoading) && hasData ? <p className="home-inline-note">{source.error || source.history.error ? '刷新失败 · 保留已存快照' : '快照刷新中 · 保留已存读数'}</p> : null}
    <div className="home-compact-list"><div><span>下一会议</span><strong>{date(source.data?.next_meeting?.meeting_date)}</strong></div><div><span>快照</span><small>{researchTime(source.data?.as_of)} · {researchQuality(source.data?.source_health.status ?? 'unknown')}</small></div></div>

  </>;
}

export function HomeLiquidity({ source, retry, workspace }: { source: WorkbenchEvidenceState['liquidity']; retry: () => void; workspace?: GoldWorkspace | null }) {
  const keys = { funding: ['SOFR', 'EFFR', 'IORB'], quantity: ['RESERVES', 'TGA', 'ON_RRP_USAGE', 'WALCL'], credit: ['HY_OAS', 'IG_OAS'] };
  return <div className="home-liquidity-rows">{([['funding', '资金融资'], ['quantity', '资金数量'], ['credit', '信用压力']] as const).map(([key, label]) => {
    const group = source?.data?.groups[key];
    const facts = !source?.data ? (workspace?.factors ?? []).filter(f => keys[key].includes(f.key) && finite(f.value)).slice(0, 2) : [];
    if (facts.length) return <div key={key}><span>{label}</span><div><strong>{facts.map(f => `${f.label} ${display(f.value)} ${unitLabel(f.unit)}`).join('；')}</strong>
      <p>{facts.map(f => `${date(f.observed_at)} · ${factStatus[f.status]}`).join('；')}</p></div><small>独立观测</small></div>;
    return <div key={key}><span>{label}</span><div><strong>{group?.metrics.length ? group.metrics.slice(0, 2).map(m => `${m.label} ${display(m.value)} ${unitLabel(m.unit)}`).join('；') : '未提供'}</strong>
      <p>{group?.metrics.length ? group.metrics.slice(0, 2).map(m => `${date(m.date)} · ${researchQuality(m.quality.status)}`).join('；') : key === 'funding' ? 'SOFR · EFFR · IORB' : key === 'quantity' ? '准备金 · TGA · ON RRP · Fed 资产' : 'HY / IG OAS'}</p></div><small>{source?.error ? '刷新失败' : source?.isLoading ? '读取中' : researchQuality(group?.status ?? 'unknown')}</small></div>;
  })}{!source?.data ? <><p className="home-inline-note">流动性结论未提供；原始读数保留各自时点，不合成净流动性。</p><EvidenceGap loading={source?.isLoading} error={source?.error} label="流动性结论资料" retry={retry} /></> : null}</div>;
}

export function HomeFlows({ workspace, history, loading, error, retry }: { workspace: GoldWorkspace | null; history: WorkbenchEvidenceState['history']; loading: boolean; error: Error | null; retry: () => void }) {
  const groups = [ ['GLD 持仓', ['GLD_HOLDINGS', 'ETF_GOLD_HOLDINGS']], ['IAU 持仓', ['IAU_HOLDINGS']], ['央行月度净购', ['CENTRAL_BANK_GOLD']], ['亚洲实物溢价', ['ASIA_GOLD_PREMIUM']] ] as const;
  const find = (keys: readonly string[]) => workspace?.factors.find(f => keys.includes(f.key));
  const officialPoints = holdingsPoints(history.data);
  const official = officialPoints[officialPoints.length - 1];
  return <><table className="home-flow-table" aria-label="黄金资金与需求披露"><thead><tr><th scope="col">观察</th><th scope="col">最新可用披露</th></tr></thead><tbody>{groups.map(([label, keys], index) => { const f = find(keys); return <tr key={label}><td>{label}</td><td>{index === 0 && official ? <><strong>{display(official.value)} 吨</strong><small>{date(official.date)} · SPDR 披露{history.error ? ' · 刷新失败' : history.isLoading ? ' · 刷新中' : ''}</small></> : f ? <><strong>{display(f.value)} {unitLabel(f.unit)}</strong><small>{date(f.observed_at)} · {factStatus[f.status]}</small></> : '未提供'}</td></tr>; })}</tbody></table>
    {!workspace || error || loading ? <EvidenceGap label="资金因子" loading={loading} error={error} retry={retry} /> : null}
  </>;
}

// Same contract ordering as the detailed OI view, for presentation only.
export function expiryKey(expiry: string): number {
  const named = /^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})$/i.exec(expiry);
  if (named) return (2000 + Number(named[2])) * 100 + ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'].indexOf(named[1].toUpperCase()) + 1;
  const numeric = /^(\d{4})[-/]?(\d{2})/.exec(expiry);
  return numeric ? Number(numeric[1]) * 100 + Number(numeric[2]) : 999999;
}
export function HomeOptions({ source, retry }: { source: WorkbenchEvidenceState['cme']; retry: () => void }) {
  const data = source.data;
  const [selected, setSelected] = useState('');
  const candidates = [...(data?.nearby_large_oi_levels ?? []), ...(data?.large_oi_levels ?? [])].filter((row, i, rows) => rows.findIndex(r => r.expiry === row.expiry && r.strike === row.strike) === i);
  const expiries = Array.from(new Set([...(data?.oi_by_expiry ?? []).map(r => r.expiry), ...candidates.map(r => r.expiry)].filter((s): s is string => Boolean(s)))).sort((a, b) => expiryKey(a) - expiryKey(b) || a.localeCompare(b)).slice(0, 2);
  const window = cmeNearbyPriceWindow(data);
  const expiry = expiries.includes(selected) ? selected : expiries.find(expiry => candidates.some(r => r.expiry === expiry && window && finite(r.strike) && r.strike >= window.lower && r.strike <= window.upper)) ?? expiries[0];
  const blocked = !data || data.status === 'unavailable' || ['blocked', 'failed'].includes(String(data.data_quality?.status ?? ''));
  const rows = blocked || !window ? [] : candidates.filter(r => r.expiry === expiry && finite(r.strike) && r.strike >= window.lower && r.strike <= window.upper && [r.call_oi, r.put_oi].some(v => finite(v) && v >= 0)).sort((a, b) => a.strike! - b.strike!).slice(0, 7);
  const max = Math.max(1, ...rows.flatMap(r => [r.call_oi, r.put_oi].filter(finite)));
  return <><div className="home-chart-legend"><span className="is-purple"><i />Put OI</span><span><i />Call OI</span>{expiries.length ? <select aria-label="选择期权到期月份" value={expiry} onChange={e => setSelected(e.target.value)}>{expiries.map(e => <option key={e}>{e}</option>)}</select> : null}</div>
    {rows.length ? <svg className="home-chart" viewBox="0 0 420 150" role="img" aria-label="GC 期权 OI 左 Put 右 Call 镜像图"><text x="105" y="14" className="home-mirror-put">Put</text><text x="315" y="14" className="home-mirror-call">Call</text>
      {rows.map((r, i) => { const rowHeight = 100 / rows.length, top = 22 + i * rowHeight, height = Math.max(8, rowHeight - 6); return <g key={`${r.expiry}-${r.strike}`}><text x="210" y={top + rowHeight * .65} textAnchor="middle">{display(r.strike, 0)}</text>{([['put_oi', 'put'], ['call_oi', 'call']] as const).map(([key, side]) => { const value = r[key], width = finite(value) && value >= 0 ? scaleLinear(value, [0, max], [0, 164]) : null; return width === null ? <text key={key} x={side === 'put' ? 160 : 260} y={top + height * .7}>—</text> : <rect key={key} x={side === 'put' ? 182 - width : 238} y={top + 3} width={width} height={height} rx="2" className={`home-oi-${side}`} tabIndex={0}><title>{`${r.expiry} · GC ${r.strike} · ${side === 'put' ? 'Put' : 'Call'} ${display(value, 0)} 手`}</title></rect>; })}</g>; })}
      <text x="210" y="147" textAnchor="middle">执行价 · GC 期货 · 手</text>
    </svg> : <EvidenceGap loading={source.isLoading} error={source.error} label={blocked ? 'CME 本期结构' : !window ? 'GC 价格基准' : '所选月份 OI'} retry={retry} />}
    {rows.length && (source.error || source.isLoading) ? <p className="home-inline-note">{source.error ? '刷新失败 · 上次结构待核验' : '读取中 · 保留上次结构'}</p> : null}
    <p className="home-inline-note">{date(data?.meta.current_trade_date)} · {String(data?.data_quality.cme_status ?? '版本待核')} · {expiry ?? '月份待核'}{data?.meta.observation_only === true ? ' · 仅 OI 观测' : ''}</p>
  </>;
}

export function HomeEvents({ source, workspace, retry }: { source: WorkbenchEvidenceState['calendar']; workspace: GoldWorkspace | null; retry: () => void }) {
  const eventTime = (e: NonNullable<typeof source.data>['events'][number]) => validResearchTimestamp(e.pub_time) ? Date.parse(e.pub_time!) : researchDate(e.event_date) ? Date.parse(e.event_date!) : NaN;
  const reference = validResearchTimestamp(source.data?.generated_at) ? Date.parse(source.data!.generated_at!) : NaN;
  const dated = (source.data?.events ?? []).filter(e => Number.isFinite(eventTime(e)));
  const upcoming = dated.filter(e => e.release_state === 'upcoming' || e.release_state === 'pending' || Number.isFinite(reference) && eventTime(e) >= reference).sort((a, b) => eventTime(a) - eventTime(b));
  const recent = dated.filter(e => !upcoming.includes(e)).sort((a, b) => eventTime(b) - eventTime(a));
  const events = [...upcoming, ...recent].slice(0, 3);
  return <><div className="home-mini-event"><time>价格条件</time><div><strong>{workspace?.research.trade_plan?.current_action ?? '条件待核验'}</strong><p>{workspace?.research.trade_plan?.scenarios[0] ? '同版条件，尚未确认触发；详见策略与情景。' : '同版价格验证暂缺，不由报价替代。'}</p></div></div>
    {events.length ? events.map((e, i) => <div className="home-mini-event" key={`${e.title}-${i}`}><time>{e.release_state === 'released' ? '已公布' : e.release_state === 'upcoming' ? '下一事件' : '待核验'}</time><div><strong>{e.title}</strong><p>{e.pub_time ? researchTime(e.pub_time) : date(e.event_date)} · {e.release_state === 'released' ? `实际 ${e.actual ?? '—'} / ` : '待发布 · '}预期 {e.consensus ?? '—'} · 前值 {e.previous ?? '—'}</p></div></div>) : <EvidenceGap loading={source.isLoading} error={source.error} label="经济事件日历" retry={retry} />}
    <div className="home-mini-event"><time>恢复条件</time><div><strong>数据、结构与成本分别核验</strong><p>研究条件不代表当前可执行。</p></div></div>
    {source.data && (source.error || source.isLoading || source.data.freshness?.is_stale) ? <p className="home-inline-note">{source.error ? '刷新失败 · 保留上次日历' : source.isLoading ? '日历刷新中' : '历史日历 · 待更新'}</p> : null}
  </>;
}

/** One source disclosure in the oracle's card-foot position; never a second chart. */
export function HomeEvidenceDetails({ kind, evidence, workspace }: { kind: string; evidence: WorkbenchEvidenceState; workspace: GoldWorkspace | null }) {
  const snapshots = kind === 'policy-inflation' ? policySnapshots(evidence.fedwatch) : [];
  return <>
    {kind === 'rates-dollar' ? <p>两期已存曲线，各日期独立；缺失期限断开。利差只显示已经算好的结果。</p> : null}
    {kind === 'policy-inflation' ? <><p>相对各快照自身基准区间的概率，不是单次加息/降息概率；未归一缺口保留。</p>{snapshots.map(s => <p key={s.label}>{s.label}：{researchTime(s.snapshot?.as_of)} · 当前区间 {display(s.snapshot?.current_target_range?.lower)}—{display(s.snapshot?.current_target_range?.upper)}%；合计 {s.total === null ? '待核验' : `${display(s.total * 100, 1)}%`}。</p>)}</> : null}
    {kind === 'liquidity' ? <><p>数量、融资价格与信用分别阅读，不拼接为净流动性。质量、来源与日期逐项核验。</p><WorkbenchLiquidity source={evidence.liquidity} refetch={evidence.refetch} /></> : null}
    {kind === 'flows' ? <><p>ETF 与 CFTC 各自披露期；SPDR 官方持金通过既有来源校验后只展示已存值，不补算增减。</p>{workspace?.factors.filter(f => /HOLDINGS|COT_|CFTC_|CENTRAL_BANK|PREMIUM/.test(f.key)).map(f => <p key={f.key}>{f.label}：{display(f.value)} {unitLabel(f.unit)} · {factChange(f)} · {researchTime(f.observed_at)} · {goldSourceLabel(f.source)} · {factStatus[f.status]}。</p>)}</> : null}
    {kind === 'cme' ? <p>只显示同月黄金期货参考价上下 6% 内已有的持仓。月度合计不拆成看涨和看跌，持仓量也不推断多空。持仓变化和 GEX 到 CME 页核对。报告参考价 {display(evidence.cme.data?.price_context.report_p0)} · 不是实时报价。</p> : null}
    {kind === 'events' ? <p>经济事件日历 · 整理 {researchTime(evidence.calendar.data?.generated_at)} · {evidence.calendar.error ? '刷新失败，保留上次记录' : evidence.calendar.isLoading ? '刷新中，保留上次记录' : evidence.calendar.data?.freshness?.is_stale ? '历史日历 · 待更新' : researchQuality(evidence.calendar.data?.status ?? 'unknown')}。待发布不作为已发生事实。</p> : null}
  </>;
}
