import { queryOptions } from "@tanstack/react-query";
import { memberRequest } from "@/features/auth/session";
import { apiFetch } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import type { AdminReviews, AdminSession } from "@/lib/api/types";

/** Whether this login session has passed the mailed code (404 for everyone but the operator). */
export const adminSessionQuery = queryOptions({
  queryKey: queryKeys.me.adminSession(),
  queryFn: ({ signal }) =>
    memberRequest(async () => (await apiFetch<AdminSession>("/admin/session", { signal })).data),
  // Read again on every visit: the twelve hours may be over.
  staleTime: 0,
});

/** Hidden reviews (longest waiting first) and the notice mails that need a hand. */
export function adminReviewsQuery(limit: number) {
  return queryOptions({
    queryKey: [...queryKeys.me.adminReviews(), { limit }],
    queryFn: ({ signal }) =>
      memberRequest(async () => (await apiFetch<AdminReviews>("/admin/reviews", { query: { limit }, signal })).data),
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

export function confirmationRequired(error: unknown): boolean {
  return isApiError(error) && error.code === "ADMIN_CONFIRMATION_REQUIRED";
}
