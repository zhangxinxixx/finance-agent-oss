import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReportArtifactContentView } from '@/types/reports';
import { ReportArtifactPanel } from './ReportArtifactPanel';

const tab: ReportArtifactContentView = {
  key: 'analysis', label: '分析稿', available: true, format: 'markdown', source_endpoint: '/analysis',
  content: '# 黄金早报 2026/12/11\n\n| 市场 | 变化 |\n|---|---|\n| 黄金 | 回落 |\n\n[来源](https://example.org)\n',
  originalContent: '单独保留的原稿',
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('copies the whole reader edition from a brief and keeps the raw copy separate', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  render(<ReportArtifactPanel tab={tab} readerBrief="仅展示摘要" />);
  expect(screen.getByText('仅展示摘要')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '复制全文' }));
  await screen.findByText(/已复制/);
  expect(writeText).toHaveBeenCalledWith(tab.content);
  fireEvent.click(screen.getByText('查看原始报告'));
  fireEvent.click(await screen.findByRole('button', { name: '复制原文' }));
  expect(writeText).toHaveBeenLastCalledWith(tab.originalContent);
});

it('retains Markdown export after clipboard denial, even in summary mode', async () => {
  vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn().mockRejectedValue(new Error('denied')) } });
  render(<ReportArtifactPanel tab={tab} />);
  fireEvent.click(screen.getByRole('button', { name: '精简摘要' }));
  fireEvent.click(screen.getByRole('button', { name: '复制全文' }));
  await screen.findByText(/复制失败/);

  const createObjectURL = vi.fn().mockReturnValue('blob:report');
  const revokeObjectURL = vi.fn();
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createObjectURL;
    static revokeObjectURL = revokeObjectURL;
  });
  let filename = '';
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    filename = this.download;
    expect(this.href).toBe('blob:report');
  });
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole('button', { name: '导出 Markdown' }));
  expect(filename).toMatch(/^黄金早报[^/]*\.md$/);
  const blob: Blob = createObjectURL.mock.calls[0][0];
  expect(blob.type).toContain('text/markdown');
  vi.runOnlyPendingTimers();
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:report');
  vi.useRealTimers();
  const reader = new FileReader();
  const text = new Promise((resolve, reject) => {
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
  expect(await text).toBe(tab.content);
});

it('omits reader actions on missing, empty and non-Markdown tabs', () => {
  const { rerender } = render(<ReportArtifactPanel tab={null} />);
  for (const patch of [{ available: false }, { content: '  ' }, { format: 'json', content: '{}' }, { format: 'html' }] as const) {
    rerender(<ReportArtifactPanel tab={{ ...tab, ...patch }} />);
    expect(screen.queryByRole('button', { name: /复制全文|导出 Markdown/ })).toBeNull();
  }
});

it('keeps whole evidence tables and repeated observations without exposing raw fields', async () => {
  const row = '| 实际利率 | 2.80% | 先回落；仍需核验。 |';
  const table = ['| 指标 | 数值 | 说明 |', '| --- | ---: | :--- |', row, row].join('\n');
  const other = ['| 指标 | 数值 | 说明 |', '| --- | ---: | :--- |', '| 美元指数 | 102 | 同期观测 |'].join('\n');
  const content = JSON.stringify({ sections: [{ body: table + '\n\n下一组\n\n' + other }],
    source_refs: [{ file_path: '/private/hidden.json' }], prompt_messages: ['private instruction'] });
  render(<ReportArtifactPanel tab={{ ...tab, key: 'evidence', format: 'json', content }} />);
  expect(screen.getAllByRole('table')).toHaveLength(2);
  expect(screen.getAllByRole('cell', { name: '2.80%' })).toHaveLength(2);
  expect(screen.getAllByRole('cell', { name: '先回落；仍需核验。' })).toHaveLength(2);
  fireEvent.click(screen.getByText('查看证据包摘要'));
  await screen.findByText(/包含 1 条引用/);
  expect(document.body.innerHTML).not.toMatch(/private instruction|hidden\.json|打开原始证据来源/);
});

it('distinguishes malformed evidence from an empty report without printing its contents', () => {
  render(<ReportArtifactPanel tab={{ ...tab, format: 'json', content: '{"private":"bad record"' }} />);
  expect(screen.getByText('证据包格式无法识别')).toBeTruthy();
  expect(document.body.innerHTML).not.toContain('bad record');
});

it('offers the original only when a bound reading copy is available', () => {
  const toggle = vi.fn();
  const { rerender } = render(<ReportArtifactPanel tab={tab} onToggleOriginal={toggle} />);
  fireEvent.click(screen.getByRole('button', { name: '查看归档原文' }));
  expect(toggle).toHaveBeenCalledTimes(1);
  rerender(<ReportArtifactPanel tab={{ ...tab, content: '原稿内容' }} showingOriginal onToggleOriginal={toggle} />);
  expect(screen.getByRole('button', { name: '返回阅读版' })).toBeTruthy();
  rerender(<ReportArtifactPanel tab={tab} />);
  expect(screen.queryByRole('button', { name: '查看归档原文' })).toBeNull();
});

it('shows the report title once and leaves it in the copied Markdown', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  render(<ReportArtifactPanel tab={tab} articleTitle="黄金早报 2026/12/11" />);
  expect(screen.queryByRole('heading', { level: 1 })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '复制全文' }));
  await screen.findByText(/已复制/);
  expect(writeText).toHaveBeenCalledWith(tab.content);
});

it('lists the period close, research cutoff and source receipts separately in Beijing time', () => {
  const content = JSON.stringify({
    report_id: 'gold_close_review:test', model: 'gpt-6.3-astra', reasoning_effort: 'xhigh',
    generation: { market_close: '2026-12-11T22:00:00Z', analysis_cutoff: '2026-12-13T05:39:36Z' },
    source_refs: [{ source_name: 'Twelve Data 现货黄金', data_date: '2026-12-11',
                    retrieved_at: '2026-12-12T09:22:35.716708Z', sha256: 'do-not-echo-digest' }],
  });
  render(<ReportArtifactPanel tab={{ ...tab, format: 'json', key: 'evidence', content }} />);
  const body = screen.getByRole('article').textContent;
  expect(body).toContain('2026-12-12 06:00:00');
  expect(body).toContain('2026-12-13 13:39:36');
  expect(body).toContain('2026-12-12 17:22:35');
  expect(body).toContain('Twelve Data 现货黄金');
  expect(body).toContain('gpt-6.3-astra');
  expect(body).not.toContain('do-not-echo-digest');
});
