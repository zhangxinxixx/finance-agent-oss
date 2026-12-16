import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { updateReportModel, type ReportModelSelection, type ReportModelSettings } from "@/adapters/settings";
import { FACard } from "@/components/shared/FACard";
import { readingErrorMessage } from "@/components/reading/readingFormat";

const effortLabel: Record<string, string> = { medium: "中等", high: "高", xhigh: "最高" };

export function ReportModelPanel({ settings }: { settings: ReportModelSettings | null }) {
  const client = useQueryClient();
  const [edits, setEdits] = useState<ReportModelSelection | null>(null);
  useEffect(() => setEdits(null), [settings?.selection.model, settings?.selection.reasoning_effort]);
  const save = useMutation({
    mutationFn: updateReportModel,
    onSuccess: () => Promise.all([
      client.invalidateQueries({ queryKey: ["settings-status"] }),
      client.invalidateQueries({ queryKey: ["settings-history"] }),
    ]),
  });
  if (!settings) return <FACard title="重点报告"><p role="alert">未读取到模型配置，请刷新后重试。</p></FACard>;
  const draft = edits ?? settings.selection;
  const changed = draft.model !== settings.selection.model || draft.reasoning_effort !== settings.selection.reasoning_effort;
  const saved = save.isSuccess && save.variables.model === settings.selection.model
    && save.variables.reasoning_effort === settings.selection.reasoning_effort;
  function setDraft(next: ReportModelSelection) {
    save.reset();
    setEdits(next);
  }

  return (
    <FACard
      title="重点报告"
      eyebrow="模型设置"
      accent="brand"
      action={<div className="flex items-center gap-2">
        <button type="button" className="v338-btn v338-btn-sm" disabled={save.isPending}
          onClick={() => setDraft(settings.default)}>选用默认值</button>
        <button type="button" className="v338-btn v338-btn-primary v338-btn-sm disabled:cursor-not-allowed disabled:opacity-50"
          disabled={!changed || save.isPending} onClick={() => save.mutate(draft)}>
          {save.isPending ? "保存中…" : "保存模型设置"}
        </button>
      </div>}
      bodyClassName="space-y-3"
    >
      <div className="grid grid-cols-2 gap-3">
        <label className="fa-label grid gap-1">分析模型
          <select className="v338-select w-full" value={draft.model} disabled={save.isPending}
            onChange={event => setDraft({ ...draft, model: event.target.value })}>
            {settings.models.map(model => <option key={model} value={model}>{model}</option>)}
          </select>
        </label>
        <label className="fa-label grid gap-1">推理强度
          <select className="v338-select w-full" value={draft.reasoning_effort} disabled={save.isPending}
            onChange={event => setDraft({ ...draft, reasoning_effort: event.target.value })}>
            {settings.efforts.map(effort => <option key={effort} value={effort}>{effortLabel[effort]}（{effort}）</option>)}
          </select>
        </label>
      </div>
      <p className="fa-muted-text">用于黄金宏观早报、周报修订、综合研判、CME 期权、宏观事件跟进和现货结构分析。保存后从下一次生成生效。</p>
      <p role="status" className="fa-body-text">当前生效　<strong>{settings.selection.model} · {settings.selection.reasoning_effort}</strong>
        {changed && !save.isPending ? "　有未保存的更改" : saved ? "　已保存" : ""}
      </p>
      {save.isError ? <p role="alert" className="fa-label text-[var(--down)]">{readingErrorMessage(save.error, "模型设置保存失败，请重试。")}</p> : null}
    </FACard>
  );
}
