"use client";

import { HydrationBoundary, useQueryClient, type DehydratedState } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError } from "./errors";
import type { SentError } from "./query-client";

const ServerTodayContext = createContext<string | null>(null);

/**
 * KST date the server rendered this page for. The first browser render reuses it so the
 * hydrating HTML matches even if the page arrives just after midnight; the browser's own date
 * takes over right after (SEO B, Codex design 6).
 */
export function useServerToday(): string | null {
  return useContext(ServerTodayContext);
}

function revive(error: unknown): ApiError | null {
  if (!error || typeof error !== "object") return null;
  const sent = error as SentError;
  return new ApiError(sent.status, sent.code, sent.message);
}

/**
 * Hands the server render's reads to the browser cache (answers and failures alike), so the
 * first browser render shows what the server HTML showed instead of a placeholder.
 *
 * A failed read is shown as that area's error in the server HTML and while the page hydrates
 * (a query would otherwise turn a failure without data into "loading" because it plans to try
 * again on mount); once the page is open, the browser asks for each failed read once more.
 */
export function ServerData({ state, today, children }: { state: DehydratedState; today?: string; children: ReactNode }) {
  const revived = useMemo<DehydratedState>(
    () => ({
      ...state,
      queries: state.queries.map((query) =>
        query.state.status === "error"
          ? {
              ...query,
              state: {
                ...query.state,
                error: revive(query.state.error),
                fetchFailureReason: revive(query.state.fetchFailureReason),
              },
            }
          : query,
      ),
    }),
    [state],
  );
  const client = useQueryClient();
  const [failed] = useState(() => {
    const keys = revived.queries.filter((query) => query.state.status === "error").map((query) => query.queryKey);
    for (const key of keys) client.setQueryDefaults(key, { retryOnMount: false });
    return keys;
  });
  useEffect(() => {
    for (const key of failed) {
      client.setQueryDefaults(key, {});
      void client.refetchQueries({ queryKey: key, exact: true, type: "active" });
    }
  }, [client, failed]);
  return (
    <ServerTodayContext.Provider value={today ?? null}>
      <HydrationBoundary state={revived}>{children}</HydrationBoundary>
    </ServerTodayContext.Provider>
  );
}
