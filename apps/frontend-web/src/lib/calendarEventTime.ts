import type { Jin10CalendarEvent } from "@/hooks/useJin10Calendar";

/** Validate a civil date without converting a date-only schedule into an instant. */
export function calendarDate(value: string | null | undefined): string | null {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const [year, month, day] = value.split("-").map(Number);
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return year > 0 && month >= 1 && month <= 12 && day >= 1 && day <= days[month - 1] ? value : null;
}

export function calendarEventTime(event: Jin10CalendarEvent): { date: string | null; time: string | null; timestamp: number | null } {
  const scheduledDate = calendarDate(event.event_date) ?? calendarDate(event.start_date);
  const raw = event.pub_time;
  // Explicit precision/status wins over any legacy placeholder timestamp.
  if (event.time_precision !== "day" && event.time_status !== "unavailable" && raw
    && /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(raw)
    && calendarDate(raw.slice(0, 10))) {
    const timestamp = Date.parse(raw);
    if (Number.isFinite(timestamp)) {
      const parts = new Intl.DateTimeFormat("en-GB", {
        timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", hourCycle: "h23",
      }).formatToParts(new Date(timestamp));
      const part = (type: string) => parts.find((item) => item.type === type)?.value;
      return { date: `${part("year")}-${part("month")}-${part("day")}`, time: `${part("hour")}:${part("minute")}`, timestamp };
    }
  }
  return { date: scheduledDate, time: null, timestamp: null };
}

export function formatCalendarEventTime(event: Jin10CalendarEvent): string {
  const { date, time } = calendarEventTime(event);
  return `${date ?? "日期未提供"} ${time ? `${time}（北京时间）` : "时间未公布/未提供"}`;
}

/** Unknown dates go last; within a day known clocks precede unspecified clocks in either direction. */
export function compareCalendarEventTime(a: Jin10CalendarEvent, b: Jin10CalendarEvent, descending = false): number {
  const left = calendarEventTime(a);
  const right = calendarEventTime(b);
  if (!left.date || !right.date) return left.date ? -1 : right.date ? 1 : 0;
  const direction = descending ? -1 : 1;
  const dateDelta = left.date.localeCompare(right.date);
  if (dateDelta) return dateDelta * direction;
  if (left.timestamp === null || right.timestamp === null) return left.timestamp !== null ? -1 : right.timestamp !== null ? 1 : 0;
  return (left.timestamp - right.timestamp) * direction;
}
