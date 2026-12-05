import { infiniteQueryOptions } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { NewsBadge, NewsItem, NewsMeta } from "@/lib/api/types";

const PAGE_SIZE = 6;

/** "주요 뉴스" list, six at a time; `badge` null = every article (NEWS-001·002). */
export function newsQuery(badge: NewsBadge | null) {
  return infiniteQueryOptions({
    queryKey: queryKeys.news.list(badge),
    queryFn: ({ pageParam, signal }) =>
      apiFetch<NewsItem[], NewsMeta>("/news", { query: { badge, cursor: pageParam, size: PAGE_SIZE }, signal }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.meta.nextCursor,
    staleTime: 5 * 60_000,
    refetchInterval: 60_000,
  });
}
