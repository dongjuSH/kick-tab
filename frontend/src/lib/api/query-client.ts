import { QueryClient, dehydrate, type DehydratedState, type FetchQueryOptions, type QueryKey } from "@tanstack/react-query";
import { isApiError } from "./errors";

export function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 60_000,
        refetchOnWindowFocus: false,
        // Retry network/5xx once; never retry 4xx (bad input, auth, rate limits).
        retry: (failureCount, error) =>
          failureCount < 1 && !(isApiError(error) && error.status >= 400 && error.status < 500),
      },
      mutations: { retry: false },
    },
  });
}

/** An error as it crosses from the server render to the browser (plain JSON). */
export interface SentError {
  status: number;
  code: string;
  message: string;
}

/**
 * Server render (SEO B): reads one query into the request's own client. A failure stays in
 * the cache as that query's error, so the page shows that area's error message (no retry here:
 * the browser tries again when the page opens).
 */
export function serverPrefetch<T, K extends QueryKey>(client: QueryClient, options: FetchQueryOptions<T, Error, T, K>) {
  return client.prefetchQuery({ ...options, retry: false });
}

function sendable(error: unknown): SentError | null {
  if (error === null || error === undefined) return null;
  return isApiError(error)
    ? { status: error.status, code: error.code, message: error.message }
    : { status: 0, code: "INTERNAL_ERROR", message: "일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요." };
}

/**
 * What the browser starts from: every read that finished, answers and failures alike. Errors
 * go as plain values (only status, code and the Korean message) and become ApiError again in
 * `ServerData`.
 */
export function serverState(client: QueryClient): DehydratedState {
  const state = dehydrate(client, {
    shouldDehydrateQuery: (query) => query.state.status === "success" || query.state.status === "error",
    shouldRedactErrors: () => false,
  });
  return {
    ...state,
    queries: state.queries.map((query) => ({
      ...query,
      state: {
        ...query.state,
        error: sendable(query.state.error) as never,
        fetchFailureReason: sendable(query.state.fetchFailureReason) as never,
      },
    })),
  };
}
