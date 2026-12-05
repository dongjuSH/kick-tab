import { queryOptions } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { ResultsMeta, ResultsPage, SeasonItem } from "@/lib/api/types";

/** Season dropdown options (HIST-002); also used by standings (chat 06). */
export const seasonsQuery = queryOptions({
  queryKey: queryKeys.seasons.all,
  queryFn: async ({ signal }) => (await apiFetch<SeasonItem[]>("/seasons", { signal })).data,
  staleTime: 60 * 60_000,
});

export interface ResultsQueryParams {
  season: number | null;
  competitions: readonly number[];
  team: number | null;
  page: number;
}

export interface ResultsAnswer {
  data: ResultsPage;
  meta: ResultsMeta;
}

/** `GET /results` for these conditions: the one request the page body and, on the server, its
 * metadata both send (the same address, so it is read once per render — SEO D). */
export function fetchResults(params: ResultsQueryParams, signal?: AbortSignal): Promise<ResultsAnswer> {
  return apiFetch<ResultsPage, ResultsMeta>("/results", {
    query: {
      season: params.season ?? undefined,
      competitions: params.competitions.length ? params.competitions.join(",") : undefined,
      team: params.team ?? undefined,
      page: params.page > 1 ? params.page : undefined,
    },
    signal,
  });
}

/** One page of finished matches. Finished results do not change by the minute: no polling. */
export function resultsQuery(params: ResultsQueryParams) {
  return queryOptions({
    queryKey: queryKeys.results.list(params),
    queryFn: ({ signal }) => fetchResults(params, signal),
    staleTime: 5 * 60_000,
  });
}
