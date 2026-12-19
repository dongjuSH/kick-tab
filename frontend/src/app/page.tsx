import type { Metadata } from "next";
import { connection } from "next/server";
import type { ReactNode } from "react";
import { StickyPanel } from "@/components/layout/StickyPanel";
import { FavoriteSchedule } from "@/features/favorites/FavoriteSchedule";
import { MainNews } from "@/features/news/MainNews";
import { newsQuery } from "@/features/news/queries";
import { competitionIds, periodKey, scheduleDate, teamParam } from "@/features/schedule/model";
import { competitionsQuery, fixtureAvailabilityQuery, fixturesByDateQuery, teamScheduleQuery } from "@/features/schedule/queries";
import { ScheduleSection } from "@/features/schedule/ScheduleSection";
import { MainStandings } from "@/features/standings/MainStandings";
import { standingsSummaryQuery } from "@/features/standings/queries";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { firstParam, type SearchParams } from "@/lib/api/search-params";
import { limitServerReads } from "@/lib/api/server-get";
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
    <div className="mx-auto grid max-w-[720px] kt-section-gap xl:max-w-none xl:grid-cols-[minmax(0,1fr)_360px]">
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
 * How long the page waits for its areas, all together (the schedule needs two reads in a row). An
 * area not read by then is sent as its error and asked again by the browser, so one slow read
 * never holds the others back for the full read limit.
 */
const HOME_READS_MS = 1_500;

/**
 * Server render of the main page (SEO B): the schedule of the URL's date / team / competitions
 * (today's match day by default, the same rule as the browser), the competitions, the common
 * period, the league summary and the first news page, read from stored data. Each read that
 * fails is that area's error; the page itself still answers 200 (design 7). Favourites are the
 * reader's own and stay in the browser. The clock is read once, after `connection()`: never
 * while prerendering, and the schedule's day and the news times start from the same moment.
 */
async function HomeData({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  await connection();
  const now = new Date();
  const today = kstTodayIso(now);
  limitServerReads(HOME_READS_MS);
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
        news={<MainNews renderedAt={now.toISOString()} />}
        standings={<MainStandings />}
      />
    </ServerData>
  );
}

/*
 * The page waits for its stored data and answers with the content in place (no Suspense around it):
 * a streamed body would sit in a hidden block after the footer until scripts move it into <main>
 * (docs/seo-improve-plan.md). `instant = false` states that this route has no static shell.
 */
export const instant = false;

/**
 * Main page (SCH-001·005, Figma 49:57 / 49:570, layout 308:4617 2026-11-19). The page title is
 * for assistive technology only; the visible page starts at "전체 경기 일정". From 1280px: two
 * bands at most 1120px wide (the content width) — schedule | favourites, news | five-league standings. Below
 * 1280px (independent of the 1024px header switch): one column at most 720px wide, in the
 * order schedule, favourites, news, standings. Each section loads and fails on its own.
 */
export default function Home({ searchParams }: PageProps<"/">) {
  return (
    <div className="kt-container kt-page-y flex-1">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: WEBSITE_JSON_LD }} />
      <h1 className="sr-only">경기 일정</h1>
      <HomeData searchParams={searchParams} />
    </div>
  );
}
