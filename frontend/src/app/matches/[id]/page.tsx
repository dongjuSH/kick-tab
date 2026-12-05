import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { Skeleton } from "@/components/ui/Skeleton";
import { MatchDetail } from "@/features/match/MatchDetail";
import { matchDescription, matchTitle } from "@/features/match/meta";
import { matchInfoQuery } from "@/features/match/queries";
import { makeQueryClient, serverPrefetch, serverState } from "@/lib/api/query-client";
import { ServerData } from "@/lib/api/ServerData";
import { matchIndexing } from "@/lib/seo/indexing";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { readMatch } from "@/lib/seo/reads";

const MATCH_ID = /^[1-9]\d{0,17}$/;

/** Its own address without the inner tabs (SEO C); the title and description name the match
 * from its stored basic information, read once with the page body (SEO D). A failed read gives
 * the general title. Cancelled matches stay indexable (only the sitemap leaves them out). */
export async function generateMetadata({ params }: PageProps<"/matches/[id]">): Promise<Metadata> {
  const { id } = await params;
  if (!MATCH_ID.test(id)) return pageMetadata({ title: "경기 상세", indexing: NOINDEX });
  const indexing = matchIndexing(Number(id));
  const info = await readMatch(Number(id));
  if (!info) return pageMetadata({ title: "경기 상세", indexing });
  return pageMetadata({ title: matchTitle(info), description: matchDescription(info), indexing });
}

function Fallback() {
  return (
    <div className="flex flex-col items-center gap-4 rounded-card border border-line bg-surface p-6" aria-busy>
      <Skeleton className="h-6 w-40" />
      <Skeleton className="h-12 w-72" />
      <Skeleton className="h-4 w-48" />
      <span className="sr-only">불러오는 중</span>
    </div>
  );
}

async function Detail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // Positive integer ids only; anything else is not a match (never another match instead).
  if (!MATCH_ID.test(id)) notFound();
  const matchId = Number(id);
  // Server render (SEO D): the basic information only (`GET /fixtures/{id}`, stored data). The
  // records, head-to-head and reviews are drawn in the browser after hydration — never here —
  // since their reads may fill gaps from the provider. A match that does not exist never gets
  // here: the proxy answers 404 first.
  const client = makeQueryClient();
  await serverPrefetch(client, matchInfoQuery(matchId));
  return (
    <ServerData state={serverState(client)}>
      <MatchDetail id={matchId} />
    </ServerData>
  );
}

/**
 * `/matches/[id]` (chat 04). The id is only known per request, so the page renders a static
 * shell and resolves the match inside Suspense (cacheComponents), with its basic information
 * rendered on the server; live matches keep refreshing in the browser.
 */
export default function MatchPage({ params }: PageProps<"/matches/[id]">) {
  return (
    <div className="kt-container flex flex-1 flex-col gap-4 py-6 lg:gap-6 lg:pt-8 lg:pb-12">
      <Suspense fallback={<Fallback />}>
        <Detail params={params} />
      </Suspense>
    </div>
  );
}
