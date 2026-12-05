import { parseImageCreditsUrl } from "@/features/image-credits/url";
import { parseResultsUrl } from "@/features/results/url";
import { isUefa, type StandingsUrl } from "@/features/standings/model";
import { parseTeamsUrl } from "@/features/teams/url";
import { NOINDEX, type Indexing } from "./metadata";

/**
 * Canonical and indexing per page (SEO C, guide §10.6, Codex design review 2026-12-05). Each
 * address is judged as the screen reads it (the same URL parsers), never by which parameters
 * happen to be present:
 * - conditions that change the content (league, season, UEFA stage, ranking type, page ≥ 2)
 *   stay in the canonical; view-only or tracking parameters are dropped;
 * - searches, a picked search candidate, too many filters and conditions the screen reports as
 *   invalid are not indexed and state no canonical (never pointed at another page's content);
 * - a season left out points to the explicit current season, and when that is not known now,
 *   no canonical is stated (rather than a guessed one).
 */
type Get = (key: string) => string | null;

function address(path: string, query: [string, string | number | null][]): string {
  const search = new URLSearchParams();
  for (const [key, value] of query) if (value !== null) search.set(key, String(value));
  const qs = search.toString();
  return qs ? `${path}?${qs}` : path;
}

const page = (n: number) => (n > 1 ? n : null);

/** Main page: the plain address only; a date, team or competition view is not indexed. */
export function homeIndexing(get: Get): Indexing {
  const view = ["date", "team", "competitions", "from"].some((key) => (get(key) ?? "") !== "");
  return view ? NOINDEX : { canonical: "/", index: true };
}

export function standingsIndexing(url: StandingsUrl, currentSeason: number | null): Indexing {
  if (url.league === null || url.seasonInvalid || url.typeInvalid) return NOINDEX;
  const uefa = isUefa(url.league);
  if (uefa && url.stageInvalid) return NOINDEX;
  const season = url.season ?? currentSeason;
  if (season === null) return { canonical: null, index: true };
  return {
    canonical: address("/standings", [
      ["league", url.league],
      ["season", season],
      // A league table has no stages: a stage in its address is ignored like on screen.
      ["stage", uefa && url.stage !== "league" ? url.stage : null],
      ["type", url.type === "goals" ? null : url.type],
    ]),
    index: true,
  };
}

/** Team and match pages: their own address, without the inner tab parameters. */
export function teamIndexing(id: number): Indexing {
  return { canonical: `/teams/${id}`, index: true };
}

export function matchIndexing(id: number): Indexing {
  return { canonical: `/matches/${id}`, index: true };
}

export function teamsIndexing(get: Get): Indexing {
  const url = parseTeamsUrl(get);
  if (url.invalid.length || url.q !== null || url.team !== null) return NOINDEX;
  return { canonical: address("/teams", [["league", url.league], ["page", page(url.page)]]), index: true };
}

/** What the service offers, from stored data; null = could not be read now. */
export interface Offered {
  current: number | null;
  /** Supported seasons (`/seasons`). */
  seasons: number[] | null;
  /** Supported competitions and the seasons each has data for (`/competitions`). */
  competitions: { id: number; seasons: { season: number; availability: string }[] }[] | null;
}

/** What one page of past results showed when it was read normally (SEO D). */
export interface ResultsList {
  /** Matches on this page. */
  matches: number;
  /** Matches for the conditions on every page. */
  total: number;
  /** Competitions whose results could not be confirmed (`failedCompetitionIds`). */
  failed: number;
}

/**
 * Past results: a season with at most one competition and its pages. A team or several
 * competitions together are filters, not pages of their own (not indexed). A season or
 * competition the service does not offer — the API refuses it (404 / 422) and the screen says
 * so — or a competition without data that season (an empty list) is not indexed either (Codex
 * N1). What cannot be read now is not held against the address: it keeps what the address
 * alone tells, like a failed read elsewhere.
 *
 * A page confirmed empty is not indexed and states no canonical (SEO D, Codex design review
 * 1): read normally, with no competition reported as unconfirmed, and no match on it — past
 * the last page, or a later page of an empty list. A failed or cut read, "not collected yet"
 * (503) and an empty page with unconfirmed competitions are not "confirmed empty".
 */
export function resultsIndexing(get: Get, offered: Offered, list: ResultsList | null = null): Indexing {
  const url = parseResultsUrl(get);
  if (list && list.failed === 0 && list.matches === 0 && (list.total > 0 || url.page > 1)) return NOINDEX;
  if (url.seasonInvalid || url.invalid.length || url.team !== null || url.competitions.length > 1) return NOINDEX;
  const season = url.season ?? offered.current;
  if (season !== null && offered.seasons !== null && !offered.seasons.includes(season)) return NOINDEX;
  const competition = url.competitions[0];
  if (competition !== undefined && offered.competitions !== null) {
    const item = offered.competitions.find((c) => c.id === competition);
    if (!item) return NOINDEX;
    if (season !== null && !item.seasons.some((s) => s.season === season && s.availability === "available")) return NOINDEX;
  }
  if (season === null) return { canonical: null, index: true };
  return {
    canonical: address("/results", [
      ["season", season],
      ["competitions", url.competitions[0] ?? null],
      ["page", page(url.page)],
    ]),
    index: true,
  };
}

export function imageCreditsIndexing(get: Get): Indexing {
  const url = parseImageCreditsUrl(get);
  if (url.invalid.length || url.q !== null || url.player !== null) return NOINDEX;
  return { canonical: address("/image-credits", [["page", page(url.page)]]), index: true };
}
