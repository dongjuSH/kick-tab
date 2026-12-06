import type { FixtureAvailability } from "@/lib/api/types";
import type { DateAvailability } from "./DateBar";

/**
 * Main schedule rules shared by the browser screen and the server render (SEO B): both pick
 * the same date for the same URL, so the server HTML and the first browser render agree.
 */

type PeriodDate = FixtureAvailability["dates"][number];

/** One covered date under the chosen competitions (empty list = every competition). */
export function rowAvailability(row: PeriodDate, ids: readonly number[]): DateAvailability {
  const any = (values: readonly number[]) => values.some((id) => !ids.length || ids.includes(id));
  const exists = any(row.competitionIds);
  return any(row.unknownCompetitionIds) ? (exists ? "partial" : "unknown") : exists ? "ready" : "empty";
}

/**
 * Default match day of the date view (SCH-002, 2026-11-19): today when it has a match,
 * otherwise the nearest later match day; null when the period has no today/future date.
 */
export function defaultMatchDate(dates: readonly string[], today: string): string | null {
  return dates.find((date) => date >= today) ?? null;
}

/** Date the date view lists for this URL, or null when it lists none (no date to read). */
export function scheduleDate(
  period: FixtureAvailability,
  urlDate: string | null,
  competitions: readonly number[],
): string | null {
  const periodDates = period.dates.map((row) => row.date);
  if (urlDate !== null) return periodDates.includes(urlDate) ? urlDate : null;
  const barDates = period.dates.filter((row) => rowAvailability(row, competitions) !== "empty").map((row) => row.date);
  return defaultMatchDate(barDates, period.today);
}

// Date bar drawing window (post-launch ⑤): at most 12 dates are in view (PC 736px row), so a
// full row on each side of the view is drawn; arrow paging and touch flicks scroll into dates
// that are already buttons while the next scroll event moves the window along.
const DRAWN_BEFORE = 12;
const DRAWN_AFTER = 24;

/**
 * Dates of the bar drawn as buttons: those around the first date in view (index `first`) and
 * each kept date (selected, latest past, focused) with its neighbours, so the pressed date,
 * the opening position and keyboard moves always have a real button. The rest of the period
 * is drawn as empty boxes of the same width (the season's remaining match days, 100+).
 */
export function drawnDates(
  dates: readonly string[],
  first: number,
  keep: readonly (string | null | undefined)[],
): ReadonlySet<string> {
  const drawn = new Set(dates.slice(Math.max(0, first - DRAWN_BEFORE), Math.max(0, first + DRAWN_AFTER)));
  for (const date of keep) {
    const index = date ? dates.indexOf(date) : -1;
    if (index >= 0) for (const near of dates.slice(Math.max(0, index - 1), index + 2)) drawn.add(near);
  }
  return drawn;
}

/** Team view key part: a new day or common period reads the team's matches again. */
export function periodKey(today: string, period: FixtureAvailability | undefined): string {
  return `${today}|${period?.start ?? ""}|${period?.end ?? ""}`;
}

/** Positive ids of `?competitions=`, duplicates dropped. */
export function competitionIds(value: string | null): number[] {
  if (!value) return [];
  return [...new Set(value.split(",").map(Number).filter((n) => Number.isInteger(n) && n > 0))];
}

/** `?team=` as a team id, or null. */
export function teamParam(value: string | null): number | null {
  const team = Number(value);
  return Number.isInteger(team) && team > 0 ? team : null;
}
