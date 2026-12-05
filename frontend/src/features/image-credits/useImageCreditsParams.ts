"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

import { parseImageCreditsUrl } from "./url";

export type { InvalidCondition } from "./url";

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

  const state = parseImageCreditsUrl((key) => params.get(key));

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
    ...state,
    update,
    reset,
  };
}
