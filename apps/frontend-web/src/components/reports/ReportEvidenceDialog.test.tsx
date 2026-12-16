import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, expect, it, vi } from 'vitest';
import { researchTime } from '@/components/gold-workspace/goldPresentation';
import type { ReportDetailMeta, ReportDetailView, ReportSourceRef } from '@/types/reports';
import { ReportEvidenceDialog } from './ReportEvidenceDialog';

beforeAll(() => {
  const element = HTMLElement.prototype as HTMLElement & {
    hasPointerCapture?: () => boolean;
    setPointerCapture?: () => void;
    releasePointerCapture?: () => void;
    scrollIntoView?: () => void;
  };
  element.hasPointerCapture ??= () => false;
  element.setPointerCapture ??= () => {};
  element.releasePointerCapture ??= () => {};
  element.scrollIntoView ??= () => {};
});

interface EvidenceInput extends ReportSourceRef {
  prompt?: string;
}

function report(
  sourceRefs: EvidenceInput[],
  patch: { meta?: Partial<ReportDetailMeta> } & Partial<Omit<ReportDetailView, 'meta' | 'source_refs'>> = {},
): ReportDetailView {
  const meta: ReportDetailMeta = {
    type: 'final_report',
    family: 'final_report_markdown',
    title: '黄金日报',
    report_id: 'report-1',
    lifecycle_status: 'ready',
    input_snapshot_ids: ['input-snapshot-1'],
    warning_count: 0,
    artifact_count: 0,
    format: 'markdown',
    status: 'available',
    snapshot_id: 'snapshot-1',
    run_id: 'run-1',
    asOf: '2026-12-11T08:00:00Z',
    generated_at: '2026-12-11T09:30:00Z',
    ...patch.meta,
  };
  return {
    report_id: meta.report_id,
    data_status: 'available',
    artifact_refs: [],
    warnings: [],
    tabs: {},
    available_tabs: [],
    result_identity: null,
    llm_audits: [],
    ...patch,
    meta,
    source_refs: sourceRefs,
  };
}

function fieldText(label: string): string {
  return screen.getByText(label, { exact: true }).parentElement?.querySelector('dd')?.textContent ?? '';
}

function bodyRows(dialog: HTMLElement): number {
  return dialog.querySelectorAll('tbody tr').length;
}

const user = () => userEvent.setup({ delay: null });

it('shows the citation count on the trigger and does not mount rows or fetch while closed', () => {
  const fetchSpy = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('no network'));
  render(<ReportEvidenceDialog data={report([{ source_ref: 'treasury_rates', label: '指标关闭' }])} />);
  const trigger = screen.getByRole('button', { name: /本版依据/ });
  expect(trigger.className).toContain('v338-reader-tool');
  expect(trigger.textContent).toContain('1');
  expect(trigger.textContent).toContain('条引用');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByText('指标关闭')).toBeNull();
  expect(document.querySelectorAll('tbody tr')).toHaveLength(0);
  expect(fetchSpy).not.toHaveBeenCalled();
  fetchSpy.mockRestore();
});

it('marks a retained read on the trigger and inside the dialog', async () => {
  const events = user();
  const { rerender } = render(<ReportEvidenceDialog data={report([])} />);
  expect(screen.queryByText('上次读取')).toBeNull();
  rerender(<ReportEvidenceDialog data={report([])} retained />);
  expect(screen.getByRole('button', { name: /上次读取/ }).textContent).toContain('本版依据');
  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  expect(screen.getByRole('note').textContent).toContain('上次读取');
  expect(screen.getByRole('note').textContent).toContain('此前成功读到的登记引用');
});

it('separates report, snapshot and run ids from cutoff and generation times', async () => {
  const events = user();
  const reportId = `report-${'a'.repeat(64)}`;
  const snapshotId = `snapshot-${'b'.repeat(64)}`;
  const runId = `run-${'c'.repeat(64)}`;
  const inputId = `input-${'d'.repeat(64)}`;
  render(<ReportEvidenceDialog data={report([], {
    meta: {
      report_id: reportId,
      snapshot_id: snapshotId,
      run_id: runId,
      asOf: '2026-12-11T08:00:00Z',
      generated_at: '2026-12-11T09:30:00Z',
      input_snapshot_ids: [inputId, inputId],
    },
    research_identity: { snapshot_id: 'IDENTITY_SNAPSHOT_SHOULD_NOT_APPEAR', data_as_of: '1999-01-01T00:00:00Z' } as ReportDetailView['research_identity'],
    current_context: { relationship: 'current_context_only', context_as_of: 'LIVE_CONTEXT_SHOULD_NOT_APPEAR' },
  })} />);
  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  expect(fieldText('报告 ID')).toBe(reportId);
  expect(fieldText('快照 ID')).toBe(snapshotId);
  expect(fieldText('运行 ID')).toBe(runId);
  expect(fieldText('截止时间')).toBe(researchTime('2026-12-11T08:00:00Z'));
  expect(fieldText('生成时间')).toBe(researchTime('2026-12-11T09:30:00Z'));
  expect(fieldText('截止时间')).not.toBe(fieldText('生成时间'));
  for (const label of ['报告 ID', '快照 ID', '运行 ID']) {
    expect(screen.getByText(label, { exact: true }).parentElement?.querySelector('dd')?.className).toContain('report-evidence-dialog__id');
  }
  const fold = screen.getByText(/输入快照/).closest('details') as HTMLDetailsElement;
  expect(fold.open).toBe(false);
  await events.click(fold.querySelector('summary')!);
  expect(fold.open).toBe(true);
  expect(fold.textContent).toContain(inputId);
  expect(fold.textContent?.match(new RegExp(inputId, 'g'))).toHaveLength(2);
  const dialog = screen.getByRole('dialog');
  expect(dialog.textContent).not.toContain('IDENTITY_SNAPSHOT_SHOULD_NOT_APPEAR');
  expect(dialog.textContent).not.toContain(researchTime('1999-01-01T00:00:00Z'));
  expect(dialog.textContent).not.toContain('LIVE_CONTEXT_SHOULD_NOT_APPEAR');
  expect(dialog.textContent).not.toContain('独立信源');
  expect(dialog.textContent).toContain('不能证明所有结论');
});

it('keeps a missing snapshot id and does not borrow another identity', async () => {
  const events = user();
  render(<ReportEvidenceDialog data={report([], {
    meta: { snapshot_id: undefined, run_id: '   ', asOf: undefined, generated_at: undefined, input_snapshot_ids: [] },
    research_identity: { snapshot_id: 'IDENTITY_SNAPSHOT_SHOULD_NOT_APPEAR', run_id: 'IDENTITY_RUN_SHOULD_NOT_APPEAR', data_as_of: '1999-01-01T00:00:00Z' } as ReportDetailView['research_identity'],
  })} />);
  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  expect(fieldText('快照 ID')).toBe('未记录');
  expect(fieldText('运行 ID')).toBe('未记录');
  expect(fieldText('截止时间')).toBe('未提供');
  expect(fieldText('生成时间')).toBe('未提供');
  expect(screen.getByText('输入快照未记录')).toBeTruthy();
  expect(document.querySelector('details')).toBeNull();
  expect(screen.getByRole('dialog').textContent).not.toContain('IDENTITY_');
});

it('shows registered citations only and pages a 976-row sample without mounting every row', async () => {
  const events = user();
  const refs: EvidenceInput[] = Array.from({ length: 976 }, (_, index) => ({
    source_ref: index < 328 ? 'treasury_rates' : `series_${index}`,
    label: `指标${index}`,
    symbol: index === 10 ? 'DFII10' : null,
    observation_date: index === 10 ? '2026-12-02' : '2026-12-01',
    dataDate: '2026-12-01',
    asOf: '2026-12-11T08:00:00Z',
    source_url: index === 50 ? 'https://example.com/only-in-url-zz9' : 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/',
    recorded_status: index % 17 === 0 ? null : 'available',
    status: 'available',
    source_id: `source-id-${index}`,
    endpoint: `/secret/endpoint/${index}`,
    artifact_path: `storage/raw/secret-${index}.json`,
    retrieved_at: '2001-01-01T00:00:00Z',
    prompt: `PROMPT_ROW_${index}`,
  }));
  refs.push({
    source_ref: 'treasury_rates',
    label: '同链接另一条',
    source_url: 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/',
    recorded_status: 'stale',
    observation_date: '2024-01-15',
  });
  render(<ReportEvidenceDialog data={report(refs, {
    structured_payload: { prompt: 'PROMPT_DO_NOT_SHOW', borrowed: 'BORROWED_INPUT_REF' },
    meta: { source_refs: [{ source_ref: 'meta-only', label: 'META_ONLY_REF' }] },
  })} />);
  expect(screen.getByRole('button', { name: /本版依据/ }).textContent).toContain('977');
  expect(document.querySelector('tbody tr')).toBeNull();

  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  const dialog = screen.getByRole('dialog');
  expect(bodyRows(dialog)).toBe(0);
  expect(within(dialog).getAllByRole('button', { expanded: false })).toHaveLength(12);
  expect(within(dialog).getByRole('button', { name: /treasury_rates/ }).textContent).toContain('329 条引用');
  expect(dialog.textContent).not.toContain('指标10');
  await events.click(within(dialog).getByRole('button', { name: /查看更多来源/ }));
  expect(within(dialog).getAllByRole('button', { expanded: false })).toHaveLength(24);
  expect(bodyRows(dialog)).toBe(0);

  await events.click(within(dialog).getByRole('button', { name: /treasury_rates/ }));
  expect(bodyRows(dialog)).toBe(40);
  expect(within(dialog).getByText('指标0', { exact: true })).toBeTruthy();
  expect(within(dialog).queryByText('指标40', { exact: true })).toBeNull();
  expect(within(dialog).getAllByRole('link', { name: /home\.treasury\.gov/ }).length).toBeGreaterThan(1);
  await events.click(within(dialog).getByRole('button', { name: /^查看更多，/ }));
  expect(bodyRows(dialog)).toBe(80);
  expect(within(dialog).getByText('指标40', { exact: true })).toBeTruthy();
  expect(within(dialog).queryByText('指标80', { exact: true })).toBeNull();
  expect(dialog.textContent).not.toContain('source-id-0');
  expect(dialog.textContent).not.toContain('/secret/endpoint/0');
  expect(dialog.textContent).not.toContain('storage/raw/secret-0.json');
  expect(dialog.textContent).not.toContain('PROMPT_ROW_0');
  expect(dialog.textContent).not.toContain('PROMPT_DO_NOT_SHOW');
  expect(dialog.textContent).not.toContain('BORROWED_INPUT_REF');
  expect(dialog.textContent).not.toContain('META_ONLY_REF');
  expect(dialog.textContent).not.toContain(researchTime('2001-01-01T00:00:00Z'));
  expect(dialog.textContent).toContain(researchTime('2026-12-11T08:00:00Z'));

  await events.clear(within(dialog).getByRole('searchbox'));
  await events.type(within(dialog).getByRole('searchbox'), 'DFII10');
  expect(within(dialog).getByText('指标10 · DFII10')).toBeTruthy();
  expect(dialog.textContent).toContain('2026-12-02');
  expect(bodyRows(dialog)).toBe(1);
  expect(dialog.textContent).not.toContain('指标900');
  expect(dialog.textContent).not.toContain('source-id-10');

  await events.clear(within(dialog).getByRole('searchbox'));
  await events.type(within(dialog).getByRole('searchbox'), 'zz9');
  expect(within(dialog).getByText(/没有符合当前条件的引用/)).toBeTruthy();
  expect(dialog.textContent).toContain('登记总数仍是 977 条');
  expect(dialog.textContent).not.toContain('本版没有登记引用');

  await events.clear(within(dialog).getByRole('searchbox'));
  await events.click(within(dialog).getByRole('radio', { name: '未记录' }));
  expect(within(dialog).getAllByText('未记录', { exact: true }).length).toBeGreaterThan(0);
  expect(within(dialog).queryByText('可用', { exact: true })).toBeNull();
  expect(bodyRows(dialog)).toBeLessThanOrEqual(40);
});

it('groups by source name, keeps distinct rows that share a link, and filters status', async () => {
  const events = user();
  const shared = 'https://fred.stlouisfed.org/series/DFII10';
  const rows: EvidenceInput[] = [
    { source_ref: 'treasury_rates', label: '10年期实际利率', symbol: 'DFII10', observation_date: '2026-11-02', dataDate: '2026-12-01', asOf: '2026-12-11T08:00:00Z', source_url: shared, recorded_status: 'available', status: 'stale', endpoint: '/api/secret/treasury', artifact_path: 'storage/raw/secret.json', source_id: 'source-id-secret', retrieved_at: '2001-01-01T00:00:00Z', prompt: 'PROMPT_ON_ROW' },
    { source_ref: 'treasury_rates', label: '正常样本', recorded_status: 'OK', source_url: shared, observation_date: '2026-11-03' },
    { source_ref: 'treasury_rates', label: '部分样本', recorded_status: 'partial', source_url: 'javascript:alert(1)' },
    { source_ref: 'treasury_rates', label: '过期样本', recorded_status: 'stale', source_url: shared },
    { source_ref: 'treasury_rates', label: '不可用样本', recorded_status: 'unavailable', source_url: 'https://user:pass@example.com/resource' },
    { source_ref: 'treasury_rates', label: '空样本', recorded_status: 'empty' },
    { source_ref: 'treasury_rates', label: '受限样本', recorded_status: 'rate_limited' },
    { source_ref: 'treasury_rates', label: '阻断样本', recorded_status: 'network_blocked' },
    { source_ref: 'treasury_rates', label: '未记录样本', recorded_status: null, status: 'available', observation_date: '2026-10-01', asOf: '2026-12-11T08:00:00Z' },
    { source_ref: 'treasury_rates', label: '未知样本', recorded_status: 'mystery_status' },
    { source_ref: 'fred', label: '经济数据库样本', recorded_status: 'available', symbol: 'DGS10' },
  ];
  render(<ReportEvidenceDialog data={report(rows)} />);
  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  const dialog = screen.getByRole('dialog');
  const collapsed = within(dialog).getAllByRole('button', { expanded: false });
  expect(collapsed[0].textContent).toContain('美国财政部');
  expect(collapsed[0].textContent).toContain('treasury_rates');
  expect(collapsed[0].textContent).toContain('10 条引用');
  expect(collapsed[1].textContent).toContain('fred');
  expect(bodyRows(dialog)).toBe(0);

  await events.click(collapsed[0]);
  expect(within(dialog).getByText('10年期实际利率 · DFII10')).toBeTruthy();
  expect(dialog.textContent).toContain('观测');
  expect(dialog.textContent).toContain('数据');
  expect(within(dialog).getByText('可用', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('正常', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('部分可用', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('数据过期', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('不可用', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('空', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('访问受限', { exact: true })).toBeTruthy();
  expect(within(dialog).getByText('网络阻断', { exact: true })).toBeTruthy();
  const unrecordedRow = within(dialog).getByRole('row', { name: /未记录样本/ });
  expect(within(unrecordedRow).getByText('未记录', { exact: true })).toBeTruthy();
  expect(within(unrecordedRow).queryByText('可用', { exact: true })).toBeNull();
  expect(within(dialog).getByText('状态待确认', { exact: true })).toBeTruthy();
  expect(within(dialog).getAllByRole('link', { name: /fred\.stlouisfed\.org/ })).toHaveLength(3);
  expect(dialog.querySelector('a[href^="javascript:"]')).toBeNull();
  expect(dialog.innerHTML).not.toContain('user:pass');
  expect(dialog.textContent).not.toContain('source-id-secret');
  expect(dialog.textContent).not.toContain('/api/secret/treasury');
  expect(dialog.textContent).not.toContain('storage/raw/secret.json');
  expect(dialog.textContent).not.toContain('PROMPT_ON_ROW');
  expect(dialog.textContent).not.toContain(researchTime('2001-01-01T00:00:00Z'));
  expect(screen.getByText('网络阻断', { exact: true }).parentElement?.className).toContain('--down');
  expect(screen.getByText('可用', { exact: true }).parentElement?.className).toContain('--up');
  expect(screen.getByText('数据过期', { exact: true }).parentElement?.className).toContain('--warn');

  await events.click(within(dialog).getByRole('radio', { name: '异常' }));
  expect(within(dialog).queryByText('10年期实际利率 · DFII10')).toBeNull();
  expect(within(dialog).queryByText('正常样本')).toBeNull();
  expect(within(dialog).queryByText('未记录样本')).toBeNull();
  expect(within(dialog).getByText('过期样本')).toBeTruthy();
  expect(within(dialog).getByText('阻断样本')).toBeTruthy();
  expect(within(dialog).getByText('未知样本')).toBeTruthy();
  expect(bodyRows(dialog)).toBe(7);

  await events.click(within(dialog).getByRole('radio', { name: '未记录' }));
  expect(within(dialog).getByText('未记录样本')).toBeTruthy();
  expect(within(dialog).queryByText('过期样本')).toBeNull();
  expect(bodyRows(dialog)).toBe(1);

  await events.click(within(dialog).getByRole('radio', { name: '全部' }));
  await events.type(within(dialog).getByRole('searchbox'), '美国财政部');
  expect(within(dialog).getByRole('button', { name: /treasury_rates/ })).toBeTruthy();
  expect(within(dialog).queryByRole('button', { name: /fred/ })).toBeNull();
  await events.clear(within(dialog).getByRole('searchbox'));
  await events.type(within(dialog).getByRole('searchbox'), '2026-11-02');
  expect(within(dialog).getByText('10年期实际利率 · DFII10')).toBeTruthy();
  expect(bodyRows(dialog)).toBe(1);
  expect(within(dialog).queryByText('正常样本')).toBeNull();
});

it('distinguishes no registered citations from a search that matches none', async () => {
  const events = user();
  const { rerender } = render(<ReportEvidenceDialog data={report([])} />);
  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  expect(screen.getByText('本版没有登记引用。')).toBeTruthy();
  await events.type(screen.getByRole('searchbox'), 'DFII10');
  expect(screen.getByText('本版没有登记引用。')).toBeTruthy();
  expect(screen.queryByText(/没有符合当前条件的引用/)).toBeNull();

  rerender(<ReportEvidenceDialog data={report([{ source_ref: 'treasury_rates', label: '仍在的引用', recorded_status: 'available' }])} />);
  await events.clear(screen.getByRole('searchbox'));
  await events.type(screen.getByRole('searchbox'), '不存在的指标');
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText(/没有符合当前条件的引用/)).toBeTruthy();
  expect(dialog.textContent).toContain('登记总数仍是 1 条');
  expect(dialog.textContent).not.toContain('本版没有登记引用');
  expect(dialog.textContent).not.toContain('仍在的引用');
});

it('closes from the keyboard and returns focus to the trigger', async () => {
  const events = user();
  render(<ReportEvidenceDialog data={report([{ source_ref: 'treasury_rates', label: '焦点样本' }])} />);
  const trigger = screen.getByRole('button', { name: /本版依据/ });
  await events.click(trigger);
  expect(screen.getByRole('dialog', { name: '本版依据' })).toBeTruthy();
  await events.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByText('焦点样本')).toBeNull();
  expect(document.activeElement).toBe(trigger);
});

it('orders observations within a source and uses retrieval time only when capture time is absent', async () => {
  const events = user();
  render(<ReportEvidenceDialog data={report([
    { source_ref: 'treasury_rates', observation_date: '2026-11-01', symbol: 'DFII10', recorded_status: 'available' },
    { source_ref: 'treasury_rates', label: 'treasury_rates', observation_date: '2026-12-10', symbol: 'DFII10',
      retrieved_at: '2026-12-11T01:15:00Z', recorded_status: 'available' },
    { source_ref: 'opaque-private-id', source_id: 'opaque-private-id', label: 'opaque-private-id', recorded_status: null },
  ])} />);
  await events.click(screen.getByRole('button', { name: /本版依据/ }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.queryByText('opaque-private-id')).toBeNull();
  await events.click(dialog.getByRole('button', { name: /来源未提供/ }));
  expect(dialog.queryByText('opaque-private-id')).toBeNull();
  await events.click(dialog.getByRole('button', { name: /来源未提供/ }));
  await events.click(dialog.getByRole('button', { name: /treasury_rates/ }));
  const latest = dialog.getAllByRole('row')[1];
  expect(latest.textContent).toContain('2026-12-10');
  expect(latest.textContent).toContain(researchTime('2026-12-11T01:15:00Z'));
  expect(within(latest).getByText('DFII10')).toBeTruthy();
});
