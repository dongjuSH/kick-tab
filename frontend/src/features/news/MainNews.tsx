"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { useState, useSyncExternalStore } from "react";
import { ChipLabel, chipClass } from "@/components/ui/chip";
import { cx } from "@/components/ui/cx";
import { NEWS_BADGE_LABELS, NewsCard } from "@/components/common/NewsCard";
import { Button } from "@/components/ui/Button";
import { DataState } from "@/components/ui/DataState";
import { Skeleton } from "@/components/ui/Skeleton";
import type { NewsBadge } from "@/lib/api/types";
import { newsQuery } from "./queries";

const BADGES = Object.keys(NEWS_BADGE_LABELS) as NewsBadge[];

const subscribeNothing = () => () => {};

/**
 * "주요 뉴스" (NEWS-001·002, Figma 49:438 / 49:915): six cards, then "뉴스 더 보기"; league /
 * UEFA chips filter by the rule-based badge. The badge choice is not part of the schedule
 * filter reset (SCH-006).
 *
 * `renderedAt` is the moment the server rendered the page: the relative times of the server HTML and
 * of the hydrating browser both count from it, and the browser's own clock takes over right after.
 */
export function MainNews({ renderedAt }: { renderedAt: string }) {
  const [badge, setBadge] = useState<NewsBadge | null>(null);
  const news = useInfiniteQuery(newsQuery(badge));
  const articles = news.data?.pages.flatMap((page) => page.data) ?? [];
  const meta = news.data?.pages[0]?.meta;
  const hydrated = useSyncExternalStore(subscribeNothing, () => true, () => false);
  const now = hydrated ? new Date() : new Date(renderedAt);

  // Only a failure with nothing loaded replaces the list: a failed "더 보기" page or
  // background refresh keeps the articles already shown.
  const status = news.isPending
    ? "loading"
    : news.isError && articles.length === 0
      ? "error"
      : articles.length === 0
        ? "empty"
        : meta?.stale
          ? "partial"
          : "ready";

  return (
    <section
      aria-labelledby="news-title"
      className="flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad"
    >
      <h2 id="news-title" className="text-subtitle font-bold">주요 뉴스</h2>
      {/* As wide as the cards below (2026-12-04 사용자 검수); the outline is drawn inside the
          chips so the row's edge never clips it, like the standings chips. */}
      <div className="overflow-x-auto py-0.5 [scrollbar-width:none]" role="group" aria-label="뉴스 분류">
        <div className="flex w-max gap-2">
          {[null, ...BADGES].map((value) => (
            <button
              key={value ?? "all"}
              type="button"
              aria-pressed={badge === value}
              className={cx(chipClass(badge === value), "focus-visible:-outline-offset-3")}
              onClick={() => setBadge(value)}
            >
              <ChipLabel>{value ? NEWS_BADGE_LABELS[value] : "전체"}</ChipLabel>
            </button>
          ))}
        </div>
      </div>

      <DataState
        status={status}
        error={news.error}
        errorTitle="뉴스를 불러오지 못했습니다"
        onRetry={() => news.refetch()}
        emptyTitle={badge ? "선택한 분류의 뉴스가 없습니다" : "관련 한국어 뉴스가 없습니다"}
        emptyDescription={meta?.stale ? "최신 뉴스 수집에 실패했습니다." : "대회를 확실히 판단할 수 없는 기사는 보여주지 않습니다."}
        partialNotice="최신 뉴스를 불러오지 못해 마지막으로 수집한 기사를 보여줍니다."
        loadingFallback={
          <div className="grid gap-4 md:grid-cols-2">
            <Skeleton className="h-[170px]" />
            <Skeleton className="h-[170px]" />
          </div>
        }
      >
        {meta?.noNew && !meta.stale && !news.isRefetchError && (
          <p className="mb-4 rounded-control bg-subtle p-3 text-small text-fg-secondary">
            새로 수집된 뉴스가 없어 기존 목록을 표시합니다.
          </p>
        )}
        <ul className="grid gap-4 md:grid-cols-2">
          {articles.map((article) => (
            <li key={article.id}>
              <NewsCard article={article} now={now} />
            </li>
          ))}
        </ul>
        {news.hasNextPage && (
          <Button
            fullWidth
            className="mt-4"
            disabled={news.isFetchingNextPage}
            onClick={() => news.fetchNextPage()}
          >
            {news.isFetchingNextPage ? "불러오는 중" : `뉴스 더 보기 (${articles.length}/${meta?.total ?? articles.length})`}
          </Button>
        )}
        {news.isFetchNextPageError && (
          <p role="alert" className="mt-2 text-small text-error">
            추가 뉴스를 불러오지 못했습니다. 뉴스 더 보기를 다시 눌러 주세요.
          </p>
        )}
        {news.isRefetchError && (
          <p role="alert" className="mt-2 text-small text-warning">
            최신 뉴스로 갱신하지 못해 이전에 불러온 기사를 보여줍니다.
          </p>
        )}
      </DataState>

      <p className="text-caption text-fg-muted">기사 원문과 출처를 확인하세요.</p>
    </section>
  );
}
