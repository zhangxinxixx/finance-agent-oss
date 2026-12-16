import * as Tabs from "@radix-ui/react-tabs";
import type { ReactNode } from "react";
import type { BatchSlot } from "@/types/intraday-plan";
import { label, time } from "./intradayPlanLabels";

const sessions = [
  { codes: ["ASIA_OPEN"], title: "亚洲早盘", hours: "08:30" },
  { codes: ["EUROPE_PRE"], title: "欧盘前", hours: "14:25" },
  { codes: ["EVENT_PRE_WARNING"], title: "重大数据预警", hours: "T−30m" },
  { codes: ["NY_PRE", "EVENT_POST_EVAL"], title: "纽约盘前 / 数据后", hours: "20:00" },
  { codes: ["NY_MORNING_REVIEW"], title: "纽约上午复核", hours: "00:25" },
];

export function IntradaySessionTimeline({ day, timeline, current, selected, onSelect, children }: {
  day: string; timeline: BatchSlot[]; current: string; selected: string;
  onSelect: (id: string) => void; children: ReactNode;
}) {
  const groups = sessions.map((session) => ({
    ...session,
    batches: timeline.filter((batch) => session.codes.includes(batch.slot_code)),
  }));
  const group = groups.find((item) => item.batches.some((batch) => batch.batch_id === selected));

  return (
    <Tabs.Root
      className="intraday-dossier-shell"
      value={group?.codes[0] ?? ""}
      onValueChange={(code) => {
        const batches = groups.find((item) => item.codes[0] === code)?.batches;
        if (batches?.length) onSelect(batches[batches.length - 1].batch_id);
      }}
      onKeyDown={(e) => {
        if (!e.defaultPrevented && e.key === "Escape" && selected !== current) {
          onSelect(current);
          e.currentTarget.querySelector<HTMLButtonElement>('[data-current-session="true"]')?.focus();
        }
      }}
    >
      <div className="intraday-timeline">
        <div className="intraday-timeline-day">
          <span className="intraday-timeline-day-k">策略日</span>
          <time dateTime={day}>{day}</time>
        </div>
        <Tabs.List className="intraday-timeline-list" aria-label="策略日批次">
          {groups.map(({ codes, title, hours, batches }) => {
            const hasBatch = batches.length > 0;
            const isCurrent = batches.some((batch) => batch.batch_id === current);
            const latestStamp = hasBatch ? time(batches[batches.length - 1].as_of).slice(6) : hours;
            return (
              <Tabs.Trigger
                key={codes[0]}
                value={codes[0]}
                disabled={!hasBatch}
                className="intraday-session-tab"
                data-current-session={isCurrent}
                data-populated={hasBatch}
              >
                <span className="intraday-session-title">{title}</span>
                <small className="intraday-session-hours">
                  {hasBatch
                    ? `${latestStamp}${isCurrent ? " · 当前" : batches.length > 1 ? ` · ${batches.length}批` : " · 封存"}`
                    : `${hours} 待开`}
                </small>
              </Tabs.Trigger>
            );
          })}
        </Tabs.List>
      </div>

      {group && (
        <Tabs.Content value={group.codes[0]} className="intraday-batch">
          {group.batches.length > 1 && (
            <label className="intraday-batch-picker">
              <span>时段内批次</span>
              <select value={selected} onChange={(e) => onSelect(e.target.value)}>
                {group.batches.map((batch) => (
                  <option key={batch.batch_id} value={batch.batch_id}>
                    #{batch.sequence_no} · {time(batch.as_of)} · {label(batch.slot_code)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {children}
        </Tabs.Content>
      )}
    </Tabs.Root>
  );
}
