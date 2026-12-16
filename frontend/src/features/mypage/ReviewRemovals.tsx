"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { Badge } from "@/components/ui/Badge";
import { memberRequest } from "@/features/auth/session";
import { apiFetch } from "@/lib/api/client";
import { matchTitle } from "@/lib/format/match";
import { AreaError } from "./MyCard";
import { removalNoticeText } from "./model";
import { reviewRemovalsQuery } from "./queries";

/**
 * Reviews the operator deleted (terms 제8조 제5항, Figma 998:5149): the match, the reason and
 * the day, never the text. The first time they are drawn is recorded: the days to appeal count
 * from then.
 */
export function ReviewRemovals() {
  const query = useQuery(reviewRemovalsQuery);
  const unseen = (query.data ?? []).filter((item) => !item.seen).map((item) => item.id);
  const ids = unseen.join(",");
  useEffect(() => {
    if (!ids) return;
    // Not recorded (no connection): asked again on the next visit, the notice stays.
    memberRequest(() =>
      apiFetch<null>("/me/review-removals/seen", { method: "POST", body: { ids: ids.split(",").slice(0, 100).map(Number) } }),
    ).catch(() => {});
  }, [ids]);

  if (query.isPending) return null;
  if (!query.data) {
    return <AreaError text="운영자가 삭제한 평가 안내를 불러오지 못했습니다." onRetry={() => void query.refetch()} />;
  }
  if (query.data.length === 0) return null;
  return (
    <ul aria-label="운영자가 삭제한 평가" className="flex flex-col gap-2">
      {query.data.map((item) => (
        <li key={item.id} className="flex flex-col gap-2 rounded-control bg-subtle p-4">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-body font-bold text-fg">{matchTitle(item.match)}</p>
            <Badge tone="warning">운영자가 삭제함</Badge>
          </div>
          <p className="text-body text-fg">사유: {item.reason}</p>
          <p className="text-small break-words text-fg-secondary">{removalNoticeText(item.removedAt)}</p>
        </li>
      ))}
    </ul>
  );
}
