/**
 * Calendar arithmetic on ISO dates ("2026-12-06", KST calendar dates) for the match-day
 * calendar (post-launch ⑤). Computed in UTC so no time zone or DST shifts a day.
 */

function toUtc(date: string): Date {
  const [year, month, day] = date.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day));
}

function toIso(value: Date): string {
  return value.toISOString().slice(0, 10);
}

export function addDays(date: string, days: number): string {
  const value = toUtc(date);
  value.setUTCDate(value.getUTCDate() + days);
  return toIso(value);
}

/** Same day of another month, cut to that month's last day (1/31 + 1 month = 2/28). */
export function addMonths(date: string, months: number): string {
  const value = toUtc(date);
  const day = value.getUTCDate();
  value.setUTCDate(1);
  value.setUTCMonth(value.getUTCMonth() + months);
  const last = new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth() + 1, 0)).getUTCDate();
  value.setUTCDate(Math.min(day, last));
  return toIso(value);
}

/** "2026-12" */
export function monthKey(date: string): string {
  return date.slice(0, 7);
}

export function clampDate(date: string, min: string, max: string): string {
  return date < min ? min : date > max ? max : date;
}

/** Weeks of a month, Sunday first; days outside the month are null. */
export function monthWeeks(month: string): (string | null)[][] {
  const first = toUtc(`${month}-01`);
  const days = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
  const cells: (string | null)[] = Array(first.getUTCDay()).fill(null);
  for (let day = 1; day <= days; day += 1) cells.push(`${month}-${String(day).padStart(2, "0")}`);
  while (cells.length % 7) cells.push(null);
  return Array.from({ length: cells.length / 7 }, (_, week) => cells.slice(week * 7, week * 7 + 7));
}

/**
 * The date the calendar opens on (its tab stop): the selected day, else today, else the first
 * pickable day from today, else the first pickable day; always inside the period [min, max].
 */
export function calendarStart(
  min: string,
  max: string,
  selected: string | null,
  today: string,
  pickable: readonly string[],
): string {
  const inside = (date: string | null | undefined): date is string => !!date && min <= date && date <= max;
  const start = [selected, today, pickable.find((date) => date >= today), pickable[0]].find(inside);
  return start ?? min;
}
