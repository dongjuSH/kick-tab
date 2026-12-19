import type { Metadata } from "next";
import { resultsQuery, seasonsQuery, type ResultsQueryParams } from "@/features/results/queries";
import { ResultsSection } from "@/features/results/ResultsSection";
import { parseResultsUrl, type ResultsParams } from "@/features/results/url";
import { competitionsQuery } from "@/features/schedule/queries";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { firstParam, type SearchParams } from "@/lib/api/search-params";
import { ServerData } from "@/lib/api/ServerData";
import { resultsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";
import { currentSeason, readCompetitions, readResults, readSeasons } from "@/lib/seo/reads";

/** The list the address asks for, exactly as the screen asks for it (the same parser and query
 * key — a season left out stays left out), or null when the screen reports the address instead
 * of reading a list. */
function listRequest(url: ResultsParams): ResultsQueryParams | null {
  if (url.seasonInvalid || url.invalid.length > 0) return null;
  return { season: url.season, competitions: url.competitions, team: url.team, page: url.page };
}

/** A season the service offers (with at most one of its competitions) and its pages; other
 * filters and unsupported conditions are not indexed (SEO C, Codex N1). */
export async function generateMetadata({ searchParams }: PageProps<"/results">): Promise<Metadata> {
  const params = await searchParams;
  const get = (key: string) => firstParam(params, key);
  const request = listRequest(parseResultsUrl(get));
  const [seasons, competitions, results] = await Promise.all([
    readSeasons(),
    readCompetitions(),
    request ? readResults(request) : null,
  ]);
  const offered = {
    current: currentSeason(seasons),
    seasons: seasons?.map((item) => item.season) ?? null,
    competitions,
  };
  return pageMetadata({
    title: "지난 경기 결과",
    description: "해외 축구 지난 경기 결과를 시즌·대회별로 킥탭에서 확인하세요.",
    indexing: resultsIndexing(
      get,
      offered,
      results && {
        matches: results.data.matches.length,
        total: results.meta.total,
        failed: results.meta.failedCompetitionIds.length,
      },
    ),
  });
}

/**
 * Server render of past results (SEO D): the season list, the competitions and the page of
 * results the address names, from stored data, so the list, its match links and the page links
 * are in the first HTML. The page answers 200 like the main page; a failed read (the API's 503
 * "not collected yet" included) is that area's error message.
 */
async function ResultsData({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  const request = listRequest(parseResultsUrl((key) => firstParam(params, key)));
  const client = makeQueryClient();
  const reads: Promise<void>[] = [serverPrefetch(client, seasonsQuery), serverPrefetch(client, competitionsQuery)];
  if (request) reads.push(serverPrefetch(client, resultsQuery(request)));
  await Promise.all(reads);
  return (
    <ServerData state={serverState(client)}>
      <ResultsSection />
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
 * `/results` past results (chat 05, Figma 61:883 / 53:995). Like the main page, the visible
 * page starts with the season and filters (no intro text, HIST-001 rule 4); the page heading
 * stays for screen readers. The filters are read from the URL, so the section renders per request
 * on the server.
 */
export default function ResultsPage({ searchParams }: PageProps<"/results">) {
  return (
    <div className="kt-container kt-page-y flex-1">
      <h1 className="sr-only">지난 경기</h1>
      <ResultsData searchParams={searchParams} />
    </div>
  );
}
