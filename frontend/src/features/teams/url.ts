import { LEAGUES } from "@/features/standings/model";

/** URL conditions that were given but cannot be used (never replaced by "all" or page 1). */
export type InvalidCondition = "league" | "q" | "team" | "page";

export const SEARCH_MAX = 40;
const TEAM_ID_MAX = 2_147_483_647;

export interface TeamsParams {
  /** Five-league id; null = every league (also when the URL names an unreadable one). */
  league: number | null;
  /** Trimmed search text (Enter in the search without a candidate); null = no search. */
  q: string | null;
  /** The team picked from the search candidates; null = none. */
  team: number | null;
  page: number;
  invalid: InvalidCondition[];
}

/** A positive integer, null when the parameter is absent or empty, NaN when unreadable. */
function positive(value: string | null): number | null {
  if (value === null || value === "") return null;
  return /^[1-9]\d{0,9}$/.test(value) ? Number(value) : Number.NaN;
}

/**
 * How `/teams` reads its URL — the screen (`useTeamsParams`) and the page metadata (SEO C)
 * alike, so an address is indexed exactly as the screen shows it.
 */
export function parseTeamsUrl(get: (key: string) => string | null): TeamsParams {
  const league = positive(get("league"));
  const q = (get("q") ?? "").trim();
  // Team ids are 32-bit like the API's limit: a larger number is an unreadable condition,
  // reported without a request (Codex 지적 2).
  const rawTeam = positive(get("team"));
  const team = rawTeam !== null && rawTeam > TEAM_ID_MAX ? Number.NaN : rawTeam;
  const page = positive(get("page"));
  const invalid: InvalidCondition[] = [];
  const knownLeague = league !== null && LEAGUES.some((l) => l.id === league);
  if (league !== null && !knownLeague) invalid.push("league");
  if (q.length > SEARCH_MAX) invalid.push("q");
  if (Number.isNaN(team)) invalid.push("team");
  if (Number.isNaN(page)) invalid.push("page");
  return {
    league: knownLeague ? league : null,
    q: q && q.length <= SEARCH_MAX ? q : null,
    team: team === null || Number.isNaN(team) ? null : team,
    page: page === null || Number.isNaN(page) ? 1 : page,
    invalid,
  };
}
