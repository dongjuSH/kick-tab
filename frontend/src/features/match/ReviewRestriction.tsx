"use client";

import { useEffect } from "react";
import { checkSession } from "@/features/auth/session";
import type { Member } from "@/lib/api/types";
import { formatDotMinute } from "@/lib/format/kst";

/** Until when writing is blocked; "closing": a closing notice is in force; "refused": the
 *  member refused the changed review terms. */
export type Restriction = string | "closing" | "refused";

/** Terms 제9조: what blocks this member's reviews now, or null. */
export function reviewRestriction(member: Member): Restriction | null {
  if (member.reviewClosing) return "closing";
  return member.reviewTermsRefused ? "refused" : (member.reviewRestrictedUntil ?? null);
}

const WITHOUT_END: Record<string, string> = {
  closing: "계정 해지를 예고해 경기 평가를 작성·수정할 수 없습니다.",
  refused: "바뀐 이용약관에 동의하지 않아 경기 평가를 작성·수정할 수 없습니다.",
};

/**
 * Review restriction (terms 제9조): the notice shown where a review would be written or
 * edited — match page and my page.
 */
export function ReviewRestrictionNotice({ until }: { until: Restriction }) {
  return (
    <p role="status" className="rounded-control bg-warning-bg p-3 text-small text-warning">
      {WITHOUT_END[until] ?? `운영 정책에 따라 ${formatDotMinute(until)}까지 경기 평가를 작성·수정할 수 없습니다.`}{" "}
      문의는 kicktab.auth@gmail.com으로 보내 주세요.
    </p>
  );
}

/**
 * The restriction ends while the page is open: ask the server again at that moment, so the
 * form comes back without a reload (Codex N2). Checked each minute (long timeouts are capped
 * by the browser).
 */
export function useRestrictionEnd(until: Restriction | null) {
  useEffect(() => {
    if (!until || until in WITHOUT_END) return;
    const end = Date.parse(until);
    const timer = setInterval(() => {
      if (Date.now() >= end) void checkSession();
    }, 60_000);
    return () => clearInterval(timer);
  }, [until]);
}
