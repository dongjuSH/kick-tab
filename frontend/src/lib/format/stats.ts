import { MISSING } from "./kst";

/** A season count; missing is "—", never 0. */
export function statText(value: number | null | undefined): string {
  return value == null ? MISSING : String(value);
}

/** Provider rating ("7.123") with one decimal; missing is "—". */
export function ratingText(rating: string | number | null | undefined): string {
  if (rating == null || rating === "") return MISSING;
  const number = Number(rating);
  return Number.isFinite(number) ? number.toFixed(1) : MISSING;
}
