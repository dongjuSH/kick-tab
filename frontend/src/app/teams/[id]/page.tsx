import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { teamFixturesQuery, teamOverviewQuery } from "@/features/team-detail/queries";
import { TeamDetail } from "@/features/team-detail/TeamDetail";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { ServerData } from "@/lib/api/ServerData";
import { teamIndexing } from "@/lib/seo/indexing";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { searchTeamName } from "@/lib/seo/names";
import { readTeam } from "@/lib/seo/reads";

const TEAM_ID = /^[1-9]\d{0,8}$/;

/** "{팀명}({통용 이름}) 경기 일정·결과·선수단" from the stored team, read once with the page body (SEO C). */
export async function generateMetadata({ params }: PageProps<"/teams/[id]">): Promise<Metadata> {
  const { id } = await params;
  if (!TEAM_ID.test(id)) return pageMetadata({ title: "팀 정보", indexing: NOINDEX });
  const indexing = teamIndexing(Number(id));
  const overview = await readTeam(Number(id));
  if (!overview) return pageMetadata({ title: "팀 정보", indexing });
  const name = searchTeamName(overview.team.id, overview.team.nameKo || overview.team.nameEn);
  const league = overview.league.nameKo || overview.league.shortName;
  return pageMetadata({
    title: `${name} 경기 일정·결과·선수단`,
    description: `${name}(${league})의 경기 일정·결과·선수단을 킥탭에서 확인하세요.`,
    indexing,
  });
}

async function Detail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // Positive integer ids only; anything else is no team (never another team instead).
  if (!TEAM_ID.test(id)) notFound();
  const teamId = Number(id);
  // Server render (SEO B): the team information and the default tab (matches) from stored
  // data. A team that does not exist never gets here: the proxy answers 404 first.
  const client = makeQueryClient();
  await Promise.all([
    serverPrefetch(client, teamOverviewQuery(teamId)),
    serverPrefetch(client, teamFixturesQuery(teamId)),
  ]);
  return (
    <ServerData state={serverState(client)}>
      <TeamDetail id={teamId} />
    </ServerData>
  );
}

/*
 * The page waits for its stored data and answers with the content in place (no Suspense around it):
 * a streamed body would sit in a hidden block after the footer until scripts move it into <main>
 * (docs/seo-improve-plan.md). `instant = false` states that this route has no static shell.
 */
export const instant = false;

/** `/teams/[id]` (chat 08), rendered on the server. */
export default function TeamPage({ params }: PageProps<"/teams/[id]">) {
  return (
    <div className="kt-container kt-page-y kt-section-gap flex flex-1 flex-col">
      <Detail params={params} />
    </div>
  );
}
