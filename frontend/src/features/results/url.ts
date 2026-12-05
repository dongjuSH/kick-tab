/** URL conditions that were given but cannot be read (never replaced by "all" or page 1). */
export type InvalidCondition = "team" | "competitions" | "page";

export interface ResultsParams {
  /** Season from the URL; null = not given (the current season). */
  season: number | null;
  /** The URL named something that is not a season number (shown as unsupported). */
  seasonInvalid: boolean;
  /** Selected competition ids; empty = every competition of the season. */
  competitions: number[];
  team: number | null;
  page: number;
  /** Given but unreadable team / competitions / page: shown as an invalid condition. */
  invalid: InvalidCondition[];
}

/** The API's last page (`GET /results` page ≤ 10000): a later page is refused there (422), so it
 * is an unreadable condition here too — on screen and in the page metadata (SEO C, Codex N4). */
const PAGE_MAX = 10_000;

/** A positive integer, null when the parameter is absent or empty, NaN when unreadable. */
function positive(value: string | null): number | null {
  if (value === null || value === "") return null;
  return /^[1-9]\d{0,9}$/.test(value) ? Number(value) : Number.NaN;
}

/** Comma-separated positive ids; NaN in the list marks an unreadable part. */
function ids(value: string | null): number[] {
  if (value === null || value === "") return [];
  return [...new Set(value.split(",").map((part) => positive(part) ?? Number.NaN))];
}

/**
 * How `/results` reads its URL — the screen (`useResultsParams`) and the page metadata
 * (SEO C) alike.
 */
export function parseResultsUrl(get: (key: string) => string | null): ResultsParams {
  const season = positive(get("season"));
  const competitions = ids(get("competitions"));
  const team = positive(get("team"));
  const rawPage = positive(get("page"));
  const page = rawPage !== null && rawPage > PAGE_MAX ? Number.NaN : rawPage;
  const invalid: InvalidCondition[] = [];
  if (Number.isNaN(team)) invalid.push("team");
  if (competitions.some(Number.isNaN)) invalid.push("competitions");
  if (Number.isNaN(page)) invalid.push("page");
  return {
    season: Number.isNaN(season) ? null : season,
    seasonInvalid: Number.isNaN(season),
    competitions: competitions.filter((id) => !Number.isNaN(id)),
    team: Number.isNaN(team) ? null : team,
    page: page === null || Number.isNaN(page) ? 1 : page,
    invalid,
  };
}
