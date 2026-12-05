import { fetchResults, type ResultsQueryParams } from "@/features/results/queries";
import { apiFetch } from "@/lib/api/client";
import type { CompetitionItem, MatchInfo, SeasonItem, TeamOverview } from "@/lib/api/types";

/**
 * Stored data the page metadata names (SEO C). The same addresses the page body reads, so
 * each is read once per render (`serverGet`) and only from stored data. A failed read is null:
 * the page then uses its general title and states only what its address alone tells.
 */
async function quiet<T>(read: () => Promise<T>): Promise<T | null> {
  try {
    return await read();
  } catch {
    return null;
  }
}

export const readSeasons = () => quiet(async () => (await apiFetch<SeasonItem[]>("/seasons")).data);

export const readCompetitions = () => quiet(async () => (await apiFetch<CompetitionItem[]>("/competitions")).data);

export const readTeam = (id: number) => quiet(async () => (await apiFetch<TeamOverview>(`/teams/${id}`)).data);

/** The match page's basic information: the address its body reads (`matchInfoQuery`). */
export const readMatch = (id: number) => quiet(async () => (await apiFetch<MatchInfo>(`/fixtures/${id}`)).data);

export const readResults = (params: ResultsQueryParams) => quiet(() => fetchResults(params));

/** The current season as the service states it; null when it cannot be read now. */
export function currentSeason(seasons: SeasonItem[] | null): number | null {
  return seasons?.find((item) => item.current)?.season ?? null;
}
