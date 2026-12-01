import { queryOptions } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { CreditPlayer, ImageCreditsMeta, PhotoCredit } from "@/lib/api/types";

export interface ImageCreditsParams {
  q: string | null;
  /** A picked search candidate: only that player (then `q` is not sent). */
  player: number | null;
  page: number;
}

/** One page of shown player photo credits ('이미지 출처'). New photos come once a day. */
export function imageCreditsQuery(params: ImageCreditsParams) {
  return queryOptions({
    queryKey: queryKeys.imageCredits.list(params),
    queryFn: async ({ signal }): Promise<{ data: PhotoCredit[]; meta: ImageCreditsMeta }> =>
      apiFetch<PhotoCredit[], ImageCreditsMeta>("/image-credits", {
        query: {
          q: params.player === null ? (params.q ?? undefined) : undefined,
          player: params.player ?? undefined,
          page: params.page > 1 ? params.page : undefined,
        },
        signal,
      }),
    staleTime: 10 * 60_000,
  });
}

/** Search candidates: players with a shown photo whose Korean or English name has the words. */
export function creditPlayerSearchQuery(q: string) {
  return queryOptions({
    queryKey: queryKeys.imageCredits.search(q),
    queryFn: async ({ signal }) =>
      (await apiFetch<CreditPlayer[]>("/image-credits/players", { query: { q }, signal })).data,
    staleTime: 10 * 60_000,
  });
}
