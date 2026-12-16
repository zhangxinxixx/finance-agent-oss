import { calendarEventTime, compareCalendarEventTime } from "@/lib/calendarEventTime";
import type { Jin10CalendarEvent } from "@/hooks/useJin10Calendar";

const CALENDAR_LOOKAHEAD_DAYS = 7;

function getTodayCalendarDateKey(date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(date);
}

function addDays(dateKey: string, days: number): string {
  const date = new Date(`${dateKey}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return dateKey;
  date.setUTCDate(date.getUTCDate() + days);
  return getTodayCalendarDateKey(date);
}

function eventDateKey(event: Jin10CalendarEvent): string {
  return calendarEventTime(event).date ?? "";
}

function macroPriorityScore(event: Jin10CalendarEvent): number {
  const title = (event.title ?? "").toLowerCase();

  if (title.includes("美联储利率决定") || title.includes("央行利率决定")) return 100;
  if (title.includes("非农")) return 95;
  if (title.includes("核心pce") || title.includes("pce")) return 92;
  if (title.includes("cpi")) return 90;
  if (title.includes("初请失业金")) return 86;
  if (title.includes("失业率")) return 82;
  if (title.includes("零售销售")) return 78;
  if (title.includes("制造业") || title.includes("pmi")) return 72;
  if (title.includes("eia原油库存")) return 58;
  if (title.includes("api原油库存")) return 52;
  if (title.includes("原油库存")) return 50;
  return event.is_high_impact ? 40 : Math.min(event.star ?? 0, 5) * 6;
}

function isFutureWindowEvent(event: Jin10CalendarEvent, todayStr: string, maxDateStr: string): boolean {
  const dateKey = eventDateKey(event);
  return dateKey >= todayStr && dateKey <= maxDateStr;
}

export function sortDashboardCalendarEvents(
  events: Jin10CalendarEvent[],
  todayStr = getTodayCalendarDateKey(),
): Jin10CalendarEvent[] {
  const maxDateStr = addDays(todayStr, CALENDAR_LOOKAHEAD_DAYS);
  return [...events].sort((a, b) => {
    const da = eventDateKey(a);
    const db = eventDateKey(b);
    if (!da || !db) return da ? -1 : db ? 1 : 0;
    const aInWindow = isFutureWindowEvent(a, todayStr, maxDateStr);
    const bInWindow = isFutureWindowEvent(b, todayStr, maxDateStr);
    if (aInWindow && !bInWindow) return -1;
    if (!aInWindow && bInWindow) return 1;

    const aFuture = da >= todayStr;
    const bFuture = db >= todayStr;
    if (aFuture && !bFuture) return -1;
    if (!aFuture && bFuture) return 1;

    if (aFuture && bFuture) {
      const scoreDelta = macroPriorityScore(b) - macroPriorityScore(a);
      if (scoreDelta !== 0) return scoreDelta;
      const timeDelta = compareCalendarEventTime(a, b);
      if (timeDelta !== 0) return timeDelta;
    } else {
      const scoreDelta = macroPriorityScore(b) - macroPriorityScore(a);
      if (scoreDelta !== 0) return scoreDelta;
      const timeDelta = compareCalendarEventTime(a, b, true);
      if (timeDelta !== 0) return timeDelta;
    }

    return (b.star ?? 0) - (a.star ?? 0);
  });
}
