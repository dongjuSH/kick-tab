import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { Skeleton } from "@/components/ui/Skeleton";
import { teamFixturesQuery, teamOverviewQuery } from "@/features/team-detail/queries";
import { TeamDetail } from "@/features/team-detail/TeamDetail";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { ServerData } from "@/lib/api/ServerData";
import { teamIndexing } from "@/lib/seo/indexing";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { readTeam } from "@/lib/seo/reads";

const TEAM_ID = /^[1-9]\d{0,8}$/;

/** "{팀명} 경기 일정·결과·선수단" from the stored team, read once with the page body (SEO C). */
export async function generateMetadata({ params }: PageProps<"/teams/[id]">): Promise<Metadata> {
  const { id } = await params;
  if (!TEAM_ID.test(id)) return pageMetadata({ title: "팀 정보", indexing: NOINDEX });
  const indexing = teamIndexing(Number(id));
  const overview = await readTeam(Number(id));
  if (!overview) return pageMetadata({ title: "팀 정보", indexing });
  const name = overview.team.nameKo || overview.team.nameEn;
  const league = overview.league.nameKo || overview.league.shortName;
  return pageMetadata({
    title: `${name} 경기 일정·결과·선수단`,
    description: `${name}(${league})의 경기 일정·결과·선수단을 킥탭에서 확인하세요.`,
    indexing,
  });
}

function Fallback() {
  return (
    <div className="flex flex-col gap-4 rounded-card border border-line bg-surface p-4 lg:p-6" aria-busy>
      <div className="flex items-center gap-4">
        <Skeleton className="size-[72px] rounded-full" />
        <Skeleton className="h-8 w-48" />
      </div>
      <Skeleton className="h-11 w-48" />
      <span className="sr-only">불러오는 중</span>
    </div>
  );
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

/**
 * `/teams/[id]` (chat 08). The id is only known per request, so the page renders a static
 * shell and resolves the team inside Suspense (cacheComponents), rendering it on the server.
 */
export default function TeamPage({ params }: PageProps<"/teams/[id]">) {
  return (
    <div className="kt-container flex flex-1 flex-col gap-4 py-6 lg:gap-6 lg:pt-8 lg:pb-12">
      <Suspense fallback={<Fallback />}>
        <Detail params={params} />
      </Suspense>
    </div>
  );
}
