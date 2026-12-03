"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

/** URL conditions that were given but cannot be used (never replaced by "all" or page 1). */
export type InvalidCondition = "q" | "player" | "page";

const SEARCH_MAX = 40;
const ID_MAX = 2_147_483_647;

/** A positive integer, null when the parameter is absent or empty, NaN when unreadable. */
function positive(value: string | null): number | null {
  if (value === null || value === "") return null;
  return /^[1-9]\d{0,9}$/.test(value) ? Number(value) : Number.NaN;
}

type Change = Partial<{ q: string | null; player: number | null; page: number }>;

/**
 * '이미지 출처' state lives in the URL like team browse: `/image-credits?q=홀란&page=2` or
 * `/image-credits?player=1100` (a picked search candidate). Every change is one history step
 * and any change other than the page starts on the first page. Unreadable conditions are
 * reported, never swapped for "all" or page 1.
 */
export function useImageCreditsParams() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const q = (params.get("q") ?? "").trim();
  const rawPlayer = positive(params.get("player"));
  const player = rawPlayer !== null && rawPlayer > ID_MAX ? Number.NaN : rawPlayer;
  const page = positive(params.get("page"));
  const invalid: InvalidCondition[] = [];
  if (q.length > SEARCH_MAX) invalid.push("q");
  if (Number.isNaN(player)) invalid.push("player");
  if (Number.isNaN(page)) invalid.push("page");

  const update = useCallback(
    (change: Change) => {
      const next = new URLSearchParams(params.toString());
      const set = (key: string, value: string | null) => (value ? next.set(key, value) : next.delete(key));
      if ("q" in change) set("q", change.q?.trim() || null);
      if ("player" in change) set("player", change.player ? String(change.player) : null);
      set("page", "page" in change && change.page && change.page > 1 ? String(change.page) : null);
      const qs = next.toString();
      router.push(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [params, pathname, router],
  );

  const reset = useCallback(() => router.push(pathname, { scroll: false }), [pathname, router]);

  return {
    q: q && q.length <= SEARCH_MAX ? q : null,
    player: player === null || Number.isNaN(player) ? null : player,
    page: page === null || Number.isNaN(page) ? 1 : page,
    invalid,
    update,
    reset,
  };
}
