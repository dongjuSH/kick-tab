"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

import { parseResultsUrl, type ResultsParams } from "./url";

export type { InvalidCondition, ResultsParams } from "./url";

type Change = Partial<{ season: number; competitions: number[]; team: number | null; page: number }>;

/**
 * Past results filters live in the URL (HIST-002, guide §6.6): `?season=2025&competitions=39,45
 * &team=48&page=2`. Every change is a history step, so Back returns to the previous
 * condition or page. Season, competition and team changes go back to page 1 and keep the
 * other conditions (season change keeps team and competitions; clearing the team keeps
 * season and competitions).
 */
export function useResultsParams() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const state: ResultsParams = parseResultsUrl((key) => params.get(key));

  const go = useCallback(
    (next: URLSearchParams) => {
      const qs = next.toString();
      router.push(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router],
  );

  const update = useCallback(
    (change: Change) => {
      const next = new URLSearchParams(params.toString());
      const set = (key: string, value: string | null) => (value ? next.set(key, value) : next.delete(key));
      if ("season" in change) set("season", String(change.season));
      if ("competitions" in change) set("competitions", change.competitions?.length ? change.competitions.join(",") : null);
      if ("team" in change) set("team", change.team ? String(change.team) : null);
      // A new condition always starts on the first page.
      set("page", "page" in change && change.page && change.page > 1 ? String(change.page) : null);
      go(next);
    },
    [go, params],
  );

  /** Filter reset: the season stays; team, search text, competitions and page are cleared. */
  const reset = useCallback(() => {
    const next = new URLSearchParams();
    const season = params.get("season");
    if (season) next.set("season", season);
    go(next);
  }, [go, params]);

  return { ...state, update, reset };
}
