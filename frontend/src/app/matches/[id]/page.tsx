import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { MatchDetail } from "@/features/match/MatchDetail";
import { matchDescription, matchTitle } from "@/features/match/meta";
import { matchContextQuery, matchInfoQuery } from "@/features/match/queries";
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

async function Detail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // Positive integer ids only; anything else is not a match (never another match instead).
  if (!MATCH_ID.test(id)) notFound();
  const matchId = Number(id);
  // Server render (SEO D): the basic information and what surrounds the match (`/context`:
  // recent results, table, next matches), both stored data. The records, head-to-head and
  // reviews are drawn in the browser after hydration — never here — since their reads may fill
  // gaps from the provider. A match that does not exist never gets here: the proxy answers
  // 404 first.
  const client = makeQueryClient();
  await Promise.all([
    serverPrefetch(client, matchInfoQuery(matchId)),
    serverPrefetch(client, matchContextQuery(matchId)),
  ]);
  return (
    <ServerData state={serverState(client)}>
      <MatchDetail id={matchId} />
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
 * `/matches/[id]` (chat 04), with the match's basic information rendered on the server; live
 * matches keep refreshing in the browser.
 */
export default function MatchPage({ params }: PageProps<"/matches/[id]">) {
  return (
    <div className="kt-container kt-page-y kt-section-gap flex flex-1 flex-col">
      <Detail params={params} />
    </div>
  );
}
