import { LEGAL_DOCUMENTS } from "@/features/legal/documents";
import type { StandingsUrl } from "@/features/standings/model";
import type { RankingType, SitemapData, SitemapResponse } from "@/lib/api/types";
import { homeIndexing, matchIndexing, resultsIndexing, standingsIndexing, teamIndexing, teamsIndexing } from "./indexing";
import { SITE_ORIGIN } from "./metadata";

/**
 * sitemap.xml (SEO C, guide §10.6). The list comes from the backend's stored data
 * (`GET /sitemap`: public teams, tables, rankings and UEFA stages with shown data; matches and
 * the first pages of past results — SEO D) and every
 * address is written by the same canonical rules as the pages, so a listed address is its own
 * canonical. No `lastmod`: no stored time says when a page's content last changed.
 */
export type { SitemapData };
export type SitemapAnswer = SitemapResponse;

const none = () => null;

function standingsAddress(league: number, season: number, stage: StandingsUrl["stage"], type: RankingType): string {
  const url: StandingsUrl = { league, season, seasonInvalid: false, stage, stageInvalid: false, type, typeInvalid: false };
  return standingsIndexing(url, season).canonical as string;
}

export function sitemapPaths(data: SitemapData): string[] {
  const paths = [homeIndexing(none).canonical as string, teamsIndexing(none).canonical as string];
  for (const doc of Object.values(LEGAL_DOCUMENTS)) if (doc.published) paths.push(doc.href);
  for (const table of data.tables) {
    paths.push(standingsAddress(table.league, table.season, "league", "goals"));
    for (const type of table.types) {
      if (type !== "goals") paths.push(standingsAddress(table.league, table.season, "league", type as RankingType));
    }
    for (const stage of table.stages) {
      paths.push(standingsAddress(table.league, table.season, stage as StandingsUrl["stage"], "goals"));
    }
  }
  for (const list of data.results) paths.push(resultsAddress(list.season, list.competition));
  for (const team of data.teams) paths.push(teamIndexing(team).canonical as string);
  for (const match of data.matches) paths.push(matchIndexing(match).canonical as string);
  return [...new Set(paths)];
}

/** A first page of past results, written by the page's own canonical rule. */
function resultsAddress(season: number, competition: number | null): string {
  const query: Record<string, string> = { season: String(season) };
  if (competition !== null) query.competitions = String(competition);
  const offered = { current: null, seasons: null, competitions: null };
  return resultsIndexing((key) => query[key] ?? null, offered).canonical as string;
}

const XML_ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" };

/** One sitemap file holds at most 50,000 addresses and 50MB before compression (sitemaps.org,
 * Google). Past either, the file must be split into a sitemap index; until then a list that does
 * not fit is a failed read (the last good sitemap stays), never a file search engines refuse. */
export const SITEMAP_MAX_URLS = 50_000;
export const SITEMAP_MAX_BYTES = 50 * 1024 * 1024;

export function sitemapXml(paths: readonly string[]): string {
  if (paths.length > SITEMAP_MAX_URLS) throw new Error(`sitemap over ${SITEMAP_MAX_URLS} addresses`);
  const urls = paths.map((path) => `<url><loc>${(SITE_ORIGIN + path).replace(/[&<>"']/g, (c) => XML_ESCAPES[c])}</loc></url>`);
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join("\n")}\n</urlset>\n`;
  if (new TextEncoder().encode(xml).length > SITEMAP_MAX_BYTES) throw new Error("sitemap over 50MB");
  return xml;
}

export const SITEMAP_FRESH_MS = 60 * 60_000;
/** A list made while some league's teams were not known yet is asked again sooner. */
export const SITEMAP_PARTIAL_MS = 5 * 60_000;
/** Longest time an outside cache may keep the sitemap (seconds). */
export const SITEMAP_MAX_AGE_S = 600;

interface Kept {
  xml: string;
  at: number;
  complete: boolean;
}

const isId = (value: unknown) => Number.isInteger(value) && (value as number) > 0;
const isWords = (value: unknown) => Array.isArray(value) && value.every((item) => typeof item === "string");

/**
 * The backend's list, or an error when the answer is not that list (Codex N2): a gateway page,
 * a cut body or a changed shape is a failed read, never a sitemap with missing parts.
 */
export function readSitemapAnswer(raw: unknown): SitemapAnswer {
  const answer = raw as SitemapAnswer | null;
  const data = answer?.data;
  const valid =
    data !== undefined &&
    Array.isArray(data.teams) &&
    data.teams.every(isId) &&
    Array.isArray(data.tables) &&
    data.tables.every((t) => t && isId(t.league) && isId(t.season) && isWords(t.types) && isWords(t.stages)) &&
    Array.isArray(data.matches) &&
    data.matches.every(isId) &&
    Array.isArray(data.results) &&
    data.results.every((r) => r && isId(r.season) && (r.competition === null || isId(r.competition))) &&
    isWords(answer?.meta?.partial);
  if (!valid) throw new Error("not the sitemap list");
  return answer as SitemapAnswer;
}

/** A sitemap to send, and how long it may be kept outside this server (seconds). */
export interface SitemapCopy {
  xml: string;
  maxAge: number;
}

/**
 * The last good sitemap, kept in this server process:
 * - fresh for an hour (a partial list for 5 minutes), then made again on the next request;
 * - requests that arrive while it is being made wait for that one read (never several);
 * - a read that fails — no answer, an answer that is not the list, or an XML that cannot be
 *   made (or does not fit one file) — never replaces the kept one: the last good one is served,
 *   and with none yet a failure is null (the route answers 503, never an empty list). A new XML
 *   replaces the kept one only once it is complete (Codex N2);
 * - a partial read (some league's team list not known yet) keeps only the team list of the last
 *   complete read — joined with the teams certain now — and takes every other list as read, so
 *   new matches and results are listed even while a team list stays unknown (SEO D, Codex design
 *   review); it is asked again in 5 minutes;
 * - outside caches may keep a copy only until this server would make it again, at most 10
 *   minutes (a partial list 5, Codex N3; a copy served after a failed refresh 0);
 * - ages are measured on a monotonic clock (`performance.now()`), so a change of the system
 *   time never lengthens them (Codex N5).
 */
export function sitemapCache(load: () => Promise<unknown>, now: () => number = () => performance.now()) {
  let kept: Kept | null = null;
  /** The team list of the last complete read. */
  let certainTeams: number[] | null = null;
  let pending: Promise<void> | null = null;

  async function refresh() {
    let made: Kept;
    try {
      const answer = readSitemapAnswer(await load());
      const complete = answer.meta.partial.length === 0;
      const teams =
        complete || certainTeams === null
          ? answer.data.teams
          : [...new Set([...certainTeams, ...answer.data.teams])].sort((a, b) => a - b);
      made = { xml: sitemapXml(sitemapPaths({ ...answer.data, teams })), at: now(), complete };
      if (complete) certainTeams = teams;
    } catch {
      return;
    }
    kept = made;
  }

  // Measured on a monotonic clock (Codex N5); a copy that seems to come from the future (a clock
  // that went back) counts as expired, never as fresher.
  const left = (copy: Kept) => {
    const age = now() - copy.at;
    return age < 0 ? 0 : (copy.complete ? SITEMAP_FRESH_MS : SITEMAP_PARTIAL_MS) - age;
  };
  const copy = (from: Kept): SitemapCopy => ({
    xml: from.xml,
    maxAge: Math.max(0, Math.min(SITEMAP_MAX_AGE_S, Math.floor(left(from) / 1000))),
  });

  return async function get(): Promise<SitemapCopy | null> {
    if (kept && left(kept) > 0) return copy(kept);
    pending ??= refresh().finally(() => {
      pending = null;
    });
    await pending;
    return kept ? copy(kept) : null;
  };
}
