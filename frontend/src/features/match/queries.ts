import { queryOptions } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type {
  HeadToHead,
  MatchContext,
  MatchInfo,
  MatchRecords,
  MatchSummary,
  MatchVideoData,
  PlayerSeasonData,
  ReviewList,
  ReviewSort,
  UpdatedMeta,
} from "@/lib/api/types";
import { liveRefetchInterval } from "@/features/schedule/queries";

/**
 * Match detail queries (MAT-001~005, REV-004). Each area is fetched on its own so one
 * failure never hides the others. The match itself follows the schedule's live rule
 * (every minute while live or about to start, only while the tab is visible).
 */
export interface MatchData<T> {
  data: T;
  meta: UpdatedMeta;
}

export function matchInfoQuery(id: number) {
  return queryOptions({
    queryKey: queryKeys.matches.info(id),
    queryFn: ({ signal }): Promise<MatchData<MatchInfo>> =>
      apiFetch<MatchInfo, UpdatedMeta>(`/fixtures/${id}`, { signal }),
    refetchInterval: (query) => {
      const match = query.state.data?.data.match;
      return match ? liveRefetchInterval([match]) : false;
    },
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
}

/** Records exist from kickoff on: the page asks for them only then (no lineup polling
 * before kickoff, MAT-004 rule 4). The query has no timer of its own: `MatchRecords`
 * re-reads it once per match update while live and once on a status change, so a finish
 * costs exactly one final read (LIVE-004). The server merges requests and keeps its own
 * supplement cooldown. */
export function matchRecordsQuery(match: Pick<MatchSummary, "id">) {
  const id = match.id;
  return queryOptions({
    queryKey: queryKeys.matches.records(id),
    queryFn: ({ signal }): Promise<MatchData<MatchRecords>> =>
      apiFetch<MatchRecords, UpdatedMeta>(`/fixtures/${id}/detail`, { signal }),
    refetchOnWindowFocus: false,
  });
}

/** Season records of one lineup player with the team of this match: asked only when the
 * player's record window is opened; the server reads stored records only. */
export function playerSeasonQuery(id: number, player: number) {
  return queryOptions({
    queryKey: queryKeys.matches.playerSeason(id, player),
    queryFn: ({ signal }): Promise<MatchData<PlayerSeasonData>> =>
      apiFetch<PlayerSeasonData, UpdatedMeta>(`/fixtures/${id}/players/${player}/season`, { signal }),
    staleTime: 10 * 60_000,
  });
}

export function headToHeadQuery(id: number) {
  return queryOptions({
    queryKey: queryKeys.matches.headToHead(id),
    queryFn: ({ signal }): Promise<MatchData<HeadToHead>> =>
      apiFetch<HeadToHead, UpdatedMeta>(`/fixtures/${id}/head-to-head`, { signal }),
    staleTime: 10 * 60_000,
  });
}

/** Recent results, table places and next matches of both teams: stored data only, also read by
 * the server render (10 SEO). */
export function matchContextQuery(id: number) {
  return queryOptions({
    queryKey: queryKeys.matches.context(id),
    queryFn: ({ signal }) => apiFetch<MatchContext>(`/fixtures/${id}/context`, { signal }),
    staleTime: 10 * 60_000,
  });
}

/** `viewer`: the signed-in member's id, "guest", or null while that is not known yet (nothing
 * is asked then, so one member's answer never stands in for another's). */
export function reviewsQuery(id: number, sort: ReviewSort, viewer: string | null) {
  return queryOptions({
    queryKey: queryKeys.matches.reviews(id, sort, viewer ?? "unknown"),
    enabled: viewer !== null,
    queryFn: async ({ signal }) =>
      (await apiFetch<ReviewList>(`/fixtures/${id}/reviews`, { query: { sort }, signal })).data,
  });
}

/** The official video of a normally finished match (2026-12-14). Asked only when the video
 * tab is opened; the server reads stored links only (no YouTube request per visit). */
export function matchVideoQuery(id: number) {
  return queryOptions({
    queryKey: queryKeys.matches.video(id),
    queryFn: ({ signal }) => apiFetch<MatchVideoData>(`/fixtures/${id}/video`, { signal }),
    // A video the operator takes down (or YouTube removes) leaves an open page on return to
    // the window once a minute old (Codex N8·R7; the app default turns focus reads off).
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  });
}
