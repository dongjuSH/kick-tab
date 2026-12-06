import type { Metadata } from "next";
import { Suspense } from "react";
import { seasonsQuery } from "@/features/results/queries";
import { competitionsQuery } from "@/features/schedule/queries";
import { SectionSkeleton } from "@/features/schedule/ScheduleSection";
import { competitionLabel, isUefa, parseStandingsUrl, rankingLabel, stageLabel } from "@/features/standings/model";
import { knockoutsQuery, playerRankingsQuery, standingsQuery } from "@/features/standings/queries";
import { StandingsSection } from "@/features/standings/StandingsSection";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { firstParam, type SearchParams } from "@/lib/api/search-params";
import { ServerData } from "@/lib/api/ServerData";
import { standingsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";
import { currentSeason, readCompetitions, readSeasons } from "@/lib/seo/reads";

/**
 * "{season} {competition} 순위" from the stored season label and competition name, read once
 * with the page body (SEO C). The ranking type and a UEFA stage are their own pages; the player
 * ranking is the competition's whole season, never a stage's. A failed read gives the general
 * title, and a canonical only when the address alone tells it.
 */
export async function generateMetadata({ searchParams }: PageProps<"/standings">): Promise<Metadata> {
  const params = await searchParams;
  const url = parseStandingsUrl((key) => firstParam(params, key));
  const [seasons, competitions] = await Promise.all([readSeasons(), readCompetitions()]);
  const indexing = standingsIndexing(url, url.season ?? currentSeason(seasons));
  const general = { title: "리그 순위", indexing };
  if (url.league === null || seasons === null) return pageMetadata(general);
  const season = seasons.find((item) => item.season === (url.season ?? currentSeason(seasons)));
  if (!season) return pageMetadata(general);
  const name = competitions?.find((c) => c.id === url.league)?.nameKo || competitionLabel(url.league);
  const base = `${season.label} ${name}`;
  const type = url.typeInvalid || url.type === "goals" ? null : rankingLabel(url.type);
  const stage = isUefa(url.league) && !url.stageInvalid && url.stage !== "league" ? stageLabel(url.stage) : null;
  if (stage) {
    return pageMetadata({
      title: type ? `${base} ${stage} 대진·시즌 ${type} 순위` : `${base} ${stage} 대진`,
      description: `${base} ${stage} 대진과 경기 결과, 시즌 선수 기록을 킥탭에서 확인하세요.`,
      indexing,
    });
  }
  return pageMetadata({
    title: type ? `${base} 순위·${type} 순위` : `${base} 순위`,
    description: `${base} 팀 순위와 득점·도움·선방 등 선수 기록을 킥탭에서 확인하세요.`,
    indexing,
  });
}

/**
 * Server render of the standings page (SEO B): the table, league phase or knockout stage and
 * the player ranking the URL names, with the season list and competition names, read from
 * stored data. An unknown competition or season never gets here: the proxy answers 404 first.
 * A failed read is that area's error message.
 */
async function StandingsData({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  const url = parseStandingsUrl((key) => firstParam(params, key));
  const client = makeQueryClient();
  const reads: Promise<void>[] = [serverPrefetch(client, seasonsQuery), serverPrefetch(client, competitionsQuery)];
  if (url.league !== null && !url.seasonInvalid) {
    const { league, season } = url;
    if (!isUefa(league) || url.stage === "league") reads.push(serverPrefetch(client, standingsQuery(league, season)));
    else if (!url.stageInvalid) reads.push(serverPrefetch(client, knockoutsQuery(league, season, url.stage)));
    if (!url.typeInvalid) reads.push(serverPrefetch(client, playerRankingsQuery(league, season, url.type)));
  }
  await Promise.all(reads);
  return (
    <ServerData state={serverState(client)}>
      <StandingsSection />
    </ServerData>
  );
}

/**
 * `/standings?league=&season=&stage=&type=` league standings and UEFA stages (chat 06, Figma
 * 53:1353 / 53:2047). The page title is for assistive technology only (LEAG-002 rule 1); the
 * visible page starts at the white area. The state is read from the URL inside Suspense, so
 * the page shell is static.
 */
export default function StandingsPage({ searchParams }: PageProps<"/standings">) {
  return (
    <div className="kt-container flex-1 py-4 lg:pt-8 lg:pb-12">
      <h1 className="sr-only">리그 순위</h1>
      <Suspense fallback={<SectionSkeleton />}>
        <StandingsData searchParams={searchParams} />
      </Suspense>
    </div>
  );
}
