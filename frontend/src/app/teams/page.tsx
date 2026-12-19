import type { Metadata } from "next";
import { teamsQuery } from "@/features/teams/queries";
import { TeamsSection } from "@/features/teams/TeamsSection";
import { parseTeamsUrl } from "@/features/teams/url";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { firstParam, type SearchParams } from "@/lib/api/search-params";
import { ServerData } from "@/lib/api/ServerData";
import { teamsIndexing } from "@/lib/seo/indexing";
import { pageMetadata } from "@/lib/seo/metadata";

/** League and page are pages of their own; a search or a picked team is not (SEO C). */
export async function generateMetadata({ searchParams }: PageProps<"/teams">): Promise<Metadata> {
  const params = await searchParams;
  return pageMetadata({
    title: "해외 축구 팀 목록",
    description: "프리미어리그·라리가·세리에 A·분데스리가·리그 1 팀을 킥탭에서 찾아보세요.",
    indexing: teamsIndexing((key) => firstParam(params, key)),
  });
}

/**
 * Server render of the team list: the league and page the address names, from stored data, so the
 * team links are in the first HTML. A search or a picked team (not indexed) is read in the browser,
 * and a condition the screen reports as invalid is never asked.
 */
async function TeamsData({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  const { league, q, team, page, invalid } = parseTeamsUrl((key) => firstParam(params, key));
  const client = makeQueryClient();
  if (invalid.length === 0 && q === null && team === null) await serverPrefetch(client, teamsQuery({ league, q, team, page }));
  return (
    <ServerData state={serverState(client)}>
      <TeamsSection />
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
 * `/teams?league=&q=&team=&page=` team browse (chat 07, Figma 52:624 / 52:949). Like the other
 * pages, the visible page starts with the filters (no title or intro, LEAG-003 rule 1); the
 * page heading stays for screen readers.
 */
export default function TeamsPage({ searchParams }: PageProps<"/teams">) {
  return (
    <div className="kt-container kt-page-y flex-1">
      <h1 className="sr-only">팀 탐색</h1>
      <TeamsData searchParams={searchParams} />
    </div>
  );
}
