"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";
import { parseTeamsUrl, type TeamsParams } from "./url";

export { SEARCH_MAX, type InvalidCondition, type TeamsParams } from "./url";

type Change = Partial<{ league: number | null; q: string | null; team: number | null; page: number }>;

/**
 * Team browse state lives in the URL (LEAG-003, guide §6.6): `/teams?league=39&q=맨시&page=2`
 * or `/teams?team=50` (a picked search candidate). Every change is one history step, so Back
 * returns to the previous league, search or page, and any change other than the page starts
 * on the first page. A league outside the five, an unreadable team or page or an over-long
 * search is reported, never swapped for "all" or page 1.
 */
export function useTeamsParams() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const state: TeamsParams = parseTeamsUrl((key) => params.get(key));

  const update = useCallback(
    (change: Change) => {
      const next = new URLSearchParams(params.toString());
      const set = (key: string, value: string | null) => (value ? next.set(key, value) : next.delete(key));
      if ("league" in change) set("league", change.league ? String(change.league) : null);
      if ("q" in change) set("q", change.q?.trim() || null);
      if ("team" in change) set("team", change.team ? String(change.team) : null);
      // A new league or search always starts on the first page.
      set("page", "page" in change && change.page && change.page > 1 ? String(change.page) : null);
      const qs = next.toString();
      router.push(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [params, pathname, router],
  );

  /** Clears league, search and page. */
  const reset = useCallback(() => router.push(pathname, { scroll: false }), [pathname, router]);

  return { ...state, update, reset };
}
