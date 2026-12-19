import type { Metadata } from "next";
import { seasonsQuery } from "@/features/results/queries";
import { competitionsQuery } from "@/features/schedule/queries";
import { isUefa, listedCompetitionName, parseStandingsUrl } from "@/features/standings/model";
import { knockoutsQuery, playerRankingsQuery, standingsQuery } from "@/features/standings/queries";
import { StandingsSection } from "@/features/standings/StandingsSection";
import { standingsStage, standingsTitle } from "@/features/standings/title";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { firstParam, type SearchParams } from "@/lib/api/search-params";
import { ServerData } from "@/lib/api/ServerData";
import { standingsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";
import { currentSeason, readCompetitions, readSeasons } from "@/lib/seo/reads";

/**
 * "{competition} 순위 {season}" (`standingsTitle`) from the stored season label and competition name, read once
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
  const name = listedCompetitionName(url.league, competitions);
  const stage = standingsStage(url);
  return pageMetadata({
    title: standingsTitle({ ...url, league: url.league }, name, season.label),
    description: stage
      ? `${season.label} ${name} ${stage} 대진과 경기 결과, 시즌 선수 기록을 킥탭에서 확인하세요.`
      : `${season.label} ${name} 팀 순위와 득점·도움·선방 등 선수 기록을 킥탭에서 확인하세요.`,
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

/*
 * The page waits for its stored data and answers with the content in place (no Suspense around it):
 * a streamed body would sit in a hidden block after the footer until scripts move it into <main>
 * (docs/seo-improve-plan.md). `instant = false` states that this route has no static shell.
 */
export const instant = false;

/**
 * `/standings?league=&season=&stage=&type=` league standings and UEFA stages (chat 06, Figma
 * 53:1353 / 53:2047). The page title is for assistive technology only (LEAG-002 rule 1) and names
 * the table shown (`StandingsSection`); the visible page starts at the white area.
 */
export default function StandingsPage({ searchParams }: PageProps<"/standings">) {
  return (
    <div className="kt-container kt-page-y flex-1">
      <StandingsData searchParams={searchParams} />
    </div>
  );
}
