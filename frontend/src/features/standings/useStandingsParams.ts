"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";
import type { RankingType } from "@/lib/api/types";
import { isUefa, parseStandingsUrl, type StandingsUrl, type UefaStage } from "./model";

export type StandingsParams = StandingsUrl;

type Change = Partial<{ league: number; season: number; stage: UefaStage }>;

/**
 * Standings state lives in the URL (LEAG-002, guide §6.6): `/standings?league=2&season=2025
 * &stage=r16` or `/standings?league=78&type=saves`. Competition, season and stage changes are
 * history steps (Back returns to the previous view); a new competition opens on its default
 * (UEFA: the league phase, rule 2). The ranking type is kept across them and only replaces
 * the current entry, like a tab. Anything the service does not offer is reported, never
 * swapped for something else.
 */
export function useStandingsParams() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const state: StandingsParams = parseStandingsUrl((key) => params.get(key));

  const href = useCallback(
    (change: Change & { type?: RankingType }) => {
      const next = new URLSearchParams(params.toString());
      if (change.league !== undefined) {
        next.set("league", String(change.league));
        next.delete("stage");
      }
      if (change.season !== undefined) next.set("season", String(change.season));
      if (change.stage !== undefined) {
        if (change.stage === "league") next.delete("stage");
        else next.set("stage", change.stage);
      }
      if (change.type !== undefined) next.set("type", change.type);
      return `${pathname}?${next.toString()}`;
    },
    [params, pathname],
  );

  const select = useCallback(
    (change: Change) => router.push(href(change), { scroll: false }),
    [href, router],
  );

  /**
   * Same table, another list: no extra Back step (guide §3.1). Each ranking type is a page of
   * its own in search results (SEO C), so the address change goes through the router: the
   * page title, canonical and shared-link title follow the new type (a bare history change
   * would leave the previous ones). Scroll position stays.
   */
  const selectType = useCallback(
    (type: RankingType) => router.replace(href({ type }), { scroll: false }),
    [href, router],
  );

  return { ...state, uefa: state.league !== null && isUefa(state.league), select, selectType };
}
