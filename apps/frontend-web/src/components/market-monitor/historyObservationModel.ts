export interface HistoryObservation {
  date: string;
}

const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;
const ISO_TIMESTAMP = /^(\d{4})-(\d{2})-(\d{2})T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/;

function validCalendarDate(year: number, month: number, day: number): boolean {
  const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const daysInMonth = [31, leapYear ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
  return Number.isInteger(year) && month >= 1 && month <= 12 && day >= 1 && day <= (daysInMonth ?? 0);
}

/** Parse only real calendar dates or complete ISO timestamps; Date.parse alone normalizes invalid days. */
function observationTime(value: unknown): number | null {
  if (typeof value !== "string") return null;
  const dateMatch = value.match(DATE_ONLY);
  const timestampMatch = value.match(ISO_TIMESTAMP);
  const match = dateMatch ?? timestampMatch;
  if (!match || !validCalendarDate(Number(match[1]), Number(match[2]), Number(match[3]))) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Keep dates attached to their values; invalid dates and missing values break lines. */
export function historyObservationSegments(rows: HistoryObservation[], key: string) {
  const segments: Array<Array<{ date: string; time: number; value: number }>> = [];
  let dateBlock: Array<{ date: string; time: number; value: unknown }> = [];

  const flushDateBlock = () => {
    dateBlock.sort((a, b) => a.time - b.time);
    let current: (typeof segments)[number] = [];
    for (const row of dateBlock) {
      if (typeof row.value !== "number" || !Number.isFinite(row.value)) {
        if (current.length) segments.push(current);
        current = [];
      } else {
        current.push({ date: row.date, time: row.time, value: row.value });
      }
    }
    if (current.length) segments.push(current);
    dateBlock = [];
  };

  for (const row of rows) {
    const time = observationTime(row?.date);
    if (time === null) {
      flushDateBlock();
      continue;
    }
    dateBlock.push({ date: row.date, time, value: (row as unknown as Record<string, unknown>)[key] });
  }
  flushDateBlock();
  return segments;
}
