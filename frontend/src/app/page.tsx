import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Suspense } from "react";
import { StickyPanel } from "@/components/layout/StickyPanel";
import { FavoriteSchedule } from "@/features/favorites/FavoriteSchedule";
import { MainNews } from "@/features/news/MainNews";
import { newsQuery } from "@/features/news/queries";
import { competitionIds, periodKey, scheduleDate, teamParam } from "@/features/schedule/model";
import { competitionsQuery, fixtureAvailabilityQuery, fixturesByDateQuery, teamScheduleQuery } from "@/features/schedule/queries";
import { ScheduleSection, SectionSkeleton } from "@/features/schedule/ScheduleSection";
import { MainStandings } from "@/features/standings/MainStandings";
import { standingsSummaryQuery } from "@/features/standings/queries";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { firstParam, type SearchParams } from "@/lib/api/search-params";
import { ServerData } from "@/lib/api/ServerData";
import { kstTodayIso } from "@/lib/format/kst";
import { homeIndexing } from "@/lib/seo/indexing";
import { HOME_DESCRIPTION, HOME_TITLE, SITE_ORIGIN, pageMetadata } from "@/lib/seo/metadata";

/** The plain main page is the site's entry in search results; its date, team or competition
 * views are not (SEO C). */
export async function generateMetadata({ searchParams }: PageProps<"/">): Promise<Metadata> {
  const params = await searchParams;
  return pageMetadata({
    title: HOME_TITLE,
    absolute: true,
    description: HOME_DESCRIPTION,
    indexing: homeIndexing((key) => firstParam(params, key)),
  });
}

/** The site's name for search results ("킥탭" for "KickTab", SEO C): fixed text, no reader input. */
const WEBSITE_JSON_LD = JSON.stringify({
  "@context": "https://schema.org",
  "@type": "WebSite",
  name: "KickTab",
  alternateName: ["킥탭"],
  url: `${SITE_ORIGIN}/`,
}).replace(/</g, "\\u003c");

function Sections({ schedule, favorites, news, standings }: Record<"schedule" | "favorites" | "news" | "standings", ReactNode>) {
  return (
    <div className="mx-auto grid max-w-[720px] gap-6 xl:max-w-none xl:grid-cols-[minmax(0,1fr)_360px]">
      <div className="min-w-0">{schedule}</div>
      <div className="min-w-0">
        <StickyPanel>{favorites}</StickyPanel>
      </div>
      <div className="min-w-0">{news}</div>
      <div className="min-w-0">
        <StickyPanel>{standings}</StickyPanel>
      </div>
    </div>
  );
}

/**
 * Server render of the main page (SEO B): the schedule of the URL's date / team / competitions
 * (today's match day by default, the same rule as the browser), the competitions, the common
 * period, the league summary and the first news page, read from stored data. Each read that
 * fails is that area's error; the page itself still answers 200 (design 7). Favourites are the
 * reader's own and stay in the browser.
 */
async function HomeData({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  const today = kstTodayIso();
  const client = makeQueryClient();
  const team = teamParam(firstParam(params, "team"));
  const date = firstParam(params, "date") || null;
  const competitions = competitionIds(firstParam(params, "competitions"));

  const schedule = async () => {
    await serverPrefetch(client, fixtureAvailabilityQuery(today));
    const period = client.getQueryState(fixtureAvailabilityQuery(today).queryKey)?.data;
    if (team !== null) {
      await serverPrefetch(client, teamScheduleQuery(team, periodKey(period?.today ?? today, period)));
      return;
    }
    const day = period ? scheduleDate(period, date, competitions) : null;
    if (day !== null) await serverPrefetch(client, fixturesByDateQuery(day));
  };
  await Promise.all([
    schedule(),
    serverPrefetch(client, competitionsQuery),
    serverPrefetch(client, standingsSummaryQuery),
    client.prefetchInfiniteQuery({ ...newsQuery(null), retry: false }),
  ]);

  return (
    <ServerData state={serverState(client)} today={today}>
      <Sections
        schedule={<ScheduleSection />}
        favorites={<FavoriteSchedule />}
        news={<MainNews />}
        standings={<MainStandings />}
      />
    </ServerData>
  );
}

/**
 * Main page (SCH-001·005, Figma 49:57 / 49:570, layout 308:4617 2026-11-19). The page title is
 * for assistive technology only; the visible page starts at "전체 경기 일정". From 1280px: two
 * bands at most 1120px wide (the content width) — schedule | favourites, news | five-league standings. Below
 * 1280px (independent of the 1024px header switch): one column at most 720px wide, in the
 * order schedule, favourites, news, standings. Each section loads and fails on its own.
 */
export default function Home({ searchParams }: PageProps<"/">) {
  const loading = <SectionSkeleton />;
  return (
    <div className="kt-container flex-1 py-4 lg:pt-8 lg:pb-12">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: WEBSITE_JSON_LD }} />
      <h1 className="sr-only">경기 일정</h1>
      {/* The schedule reads its filters from the URL, so the sections render per request. */}
      <Suspense fallback={<Sections schedule={loading} favorites={loading} news={loading} standings={loading} />}>
        <HomeData searchParams={searchParams} />
      </Suspense>
    </div>
  );
}
