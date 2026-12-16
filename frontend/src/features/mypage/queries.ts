import { memberRequest } from "@/features/auth/session";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { MyReview, ReviewRemovalItem } from "@/lib/api/types";

/** GET /me/reviews: the member's reviews, newest first (MY-003). Dropped on member change. */
export const myReviewsQuery = {
  queryKey: queryKeys.me.reviews(),
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    memberRequest(async () => (await apiFetch<MyReview[]>("/me/reviews", { signal })).data),
};

/** GET /me/review-removals: reviews the operator deleted (no text), newest first. */
export const reviewRemovalsQuery = {
  queryKey: queryKeys.me.removals(),
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    memberRequest(async () => (await apiFetch<ReviewRemovalItem[]>("/me/review-removals", { signal })).data),
};
