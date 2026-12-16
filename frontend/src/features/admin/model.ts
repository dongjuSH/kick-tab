import type { NoticeProblem, RemovalOutcome, RemovalReason } from "@/lib/api/types";
import { formatDotMinute } from "@/lib/format/kst";

/**
 * Operator page rules and texts (review moderation, user decision 2026-12-15; Figma section
 * 991:22686 and the states 992:3308). Pure functions, fixed by `tests/admin.test.mjs`.
 */

/** Terms 제8조 제2항, in its order (the server's `REASON_LABELS`). */
export const REASONS: { value: RemovalReason; label: string }[] = [
  { value: "abuse", label: "욕설·비하·혐오·차별 표현" },
  { value: "obscene", label: "음란한 내용" },
  { value: "spam", label: "광고·홍보, 같은 내용의 반복 게시" },
  { value: "personal_data", label: "다른 사람의 개인정보" },
  { value: "illegal", label: "법령에 어긋나는 정보" },
  { value: "off_topic", label: "해당 경기와 관련 없는 내용" },
];

const STEPS: Record<number, string> = {
  1: "확정 위반 1회 · 경고",
  2: "확정 위반 2회 · 7일 작성·수정 제한",
  3: "확정 위반 3회 · 30일 작성·수정 제한",
  4: "확정 위반 4회 · 해지 예고",
};

const UNCOUNTED: Record<NonNullable<RemovalOutcome["uncounted"]>, string> = {
  not_started: "위반 횟수를 세기 전이어서",
  before_start: "새 약관 시행일 전에 저장한 평가여서",
  terms: "바뀐 약관을 적용하지 않는 회원이어서",
  own: "관리자 계정의 평가여서",
  notice_pending: "직전 안내 메일이 아직 접수되지 않아",
  before_notice: "직전 안내 메일이 접수되기 전에 쓴 평가여서",
  final: "이미 해지를 예고한 회원이어서",
};

const BY_HAND = "자동 메일 4통을 이미 보낸 회원이라 안내 메일은 운영자가 직접 보내야 합니다.";

/** Under the reasons, before deleting: what the server says this deletion would do. */
export function predictText(outcome: RemovalOutcome): string {
  const { step, joined, uncounted, restrictedUntil } = outcome;
  const start = "삭제하면 되돌릴 수 없습니다.";
  if (step === null) {
    const told = uncounted === "terms" ? " 삭제 사실과 사유는 운영자가 메일로 직접 알려야 합니다." : "";
    return `${start} ${UNCOUNTED[uncounted ?? "not_started"]} 위반 횟수를 더하지 않고 메일도 보내지 않습니다.${told}`;
  }
  if (joined) {
    return `${start} 10분 안에 삭제한 평가와 한 번의 위반(${step}회)으로 묶이며, 안내 메일도 한 통만 보냅니다.`;
  }
  if (outcome.byHand) {
    const limit = restrictedUntil ? `${formatDotMinute(restrictedUntil)}까지 ` : "";
    const effect = step === 1 ? "되고" : `되며 ${limit}작성·수정을 제한하고`;
    return `${start} 이 회원의 확정 위반이 ${step}회가 ${effect}, ${BY_HAND}`;
  }
  const counted = `${start} 이 회원의 확정 위반이 ${step}회가 되며`;
  if (step === 1) return `${counted} 경고 메일을 자동으로 보냅니다.`;
  if (step === 4) return `${counted} 작성·수정을 제한하고 해지 예고 메일을 자동으로 보냅니다.`;
  const until = restrictedUntil ? `${formatDotMinute(restrictedUntil)}까지 ` : "";
  return `${counted} ${until}작성·수정을 제한하고 안내 메일을 자동으로 보냅니다.`;
}

/** The finished dialog: what the deletion did. */
export function doneText(outcome: RemovalOutcome): string {
  const { step, joined, uncounted, restrictedUntil } = outcome;
  if (step === null) {
    const told = uncounted === "terms" ? ` 이 회원(${outcome.authorNickname})에게는 삭제 사실과 사유를 운영자 메일함에서 직접 알려 주세요.` : "";
    return `${UNCOUNTED[uncounted ?? "not_started"]} 위반 횟수를 더하지 않았습니다. 작성자는 마이페이지에서 경기와 사유를 볼 수 있습니다.${told}`;
  }
  const restricted = restrictedUntil ? ` 적용(${formatDotMinute(restrictedUntil)}까지)` : "";
  const state = `${STEPS[step]}${restricted}.`;
  if (outcome.byHand) return `${state} ${BY_HAND} 10분 뒤 검수 목록의 ‘안내 메일 확인 필요’에서 처리해 주세요.`;
  if (joined) return `${state} 조금 전 삭제한 평가와 한 번의 위반으로 묶었고, 안내 메일도 한 통만 보냅니다.`;
  if (step === 4) {
    return (
      `${state} 안내 메일은 첫 삭제 10분 뒤 자동으로 보냅니다. ` +
      "메일이 회원에게 전달된 것을 확인한 날의 다음 날부터 7일이 모두 지나고 검토 중인 소명이 없을 때 서버 명령으로 해지합니다."
    );
  }
  return `${state} 안내 메일은 첫 삭제 10분 뒤 자동으로 보냅니다. 그 전에 같은 회원의 평가를 더 삭제하면 한 통으로 묶습니다.`;
}

/** A notice mail that needs a hand: failed for certain, without a clear answer, or past the
 * four automatic ones. */
export function noticeText(notice: Pick<NoticeProblem, "id" | "state" | "step">): string {
  if (notice.state === "manual") {
    return `${STEPS[notice.step]} 안내입니다. ${BY_HAND} 서버 명령 notice-text ${notice.id}의 주소와 내용으로 보낸 뒤 ‘직접 보냄’을 눌러 주세요.`;
  }
  return notice.state === "failed"
    ? `${STEPS[notice.step]} 안내를 세 번 보내지 못했습니다.`
    : "메일이 전달됐는지 확인하지 못했습니다. Resend에서 확인한 뒤 접수됐으면 ‘접수됨’을, 기록이 없을 때만 ‘다시 보내기’를 눌러 주세요.";
}

const DAY = 24 * 3600_000;

/** '처리 기한' appears for the last seven of the thirty days (terms 제8조 제7항). */
export function dueText(decideBy: string, now: number): string | null {
  const left = Date.parse(decideBy) - now;
  if (left > 7 * DAY) return null;
  const until = `${formatDotMinute(decideBy)}까지`;
  if (left <= 0) return `${until} · 기한 지남`;
  return left < DAY ? `${until} · 하루 안 남음` : `${until} · ${Math.floor(left / DAY)}일 남음`;
}
