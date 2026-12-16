"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useEffectEvent, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { checkSession, memberRequest } from "@/features/auth/session";
import { apiFetch } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import type { HeldReview, NoticeProblem } from "@/lib/api/types";
import { formatDotMinute } from "@/lib/format/kst";
import { matchTitle } from "@/lib/format/match";
import { dueText, noticeText } from "./model";
import { adminReviewsQuery, confirmationRequired } from "./queries";
import { NoticeBox, RemoveReviewDialog, type RemovalTarget } from "./RemoveReviewDialog";

const STEP = 20;

/**
 * 경기 평가 검수 (Figma 986:22015, states 992:3425~992:3598 · 995:5054): the hidden reviews,
 * the longest waiting on top, then the notice mails that need a hand.
 */
export function AdminReviewList({ onConfirmationEnded }: { onConfirmationEnded: () => void }) {
  const queryClient = useQueryClient();
  const [limit, setLimit] = useState(STEP);
  const query = useQuery({ ...adminReviewsQuery(limit), placeholderData: keepPreviousData });
  const [target, setTarget] = useState<RemovalTarget | null>(null);
  const [released, setReleased] = useState(false);
  const ended = useEffectEvent(onConfirmationEnded);
  useEffect(() => {
    if (confirmationRequired(query.error)) ended();
  }, [query.error]);

  const refresh = () => queryClient.invalidateQueries({ queryKey: queryKeys.me.adminReviews() });
  const data = query.data;

  let body;
  if (query.isError && !confirmationRequired(query.error)) {
    body = (
      <NoticeBox tone="error" title="검수 목록을 불러오지 못했습니다">
        <p className="text-body text-fg-secondary">평가의 공개 상태는 바뀌지 않았습니다.</p>
        <Button className="w-full max-w-[200px]" onClick={() => void query.refetch()}>
          다시 시도
        </Button>
      </NoticeBox>
    );
  } else if (!data) {
    body = <NoticeBox tone="neutral" title="검수 목록을 불러오고 있습니다" />;
  } else {
    body = (
      <>
        {data.reviews.length === 0 ? (
          <NoticeBox tone="neutral" title="검수할 평가가 없습니다">
            <p className="text-body text-fg-secondary">확인이 필요한 평가가 저장되면 여기에 표시합니다.</p>
          </NoticeBox>
        ) : (
          <ul className="flex flex-col gap-3">
            {data.reviews.map((review) => (
              <HeldRow
                key={`${review.id}:${review.version}`}
                review={review}
                now={query.dataUpdatedAt}
                onReleased={() => {
                  setReleased(true);
                  // The pressed button goes with its row.
                  document.getElementById("admin-reviews-title")?.focus();
                  void queryClient.invalidateQueries({ queryKey: ["matches", "reviews"] });
                  return refresh();
                }}
                onRefresh={refresh}
                onRemove={() => {
                  setReleased(false);
                  setTarget({ id: review.id, version: review.version, body: review.body, title: matchTitle(review.match) });
                }}
                onConfirmationEnded={onConfirmationEnded}
              />
            ))}
          </ul>
        )}
        {data.total > data.reviews.length && (
          <Button fullWidth disabled={query.isPlaceholderData} onClick={() => setLimit(limit + STEP)}>
            {`더 보기 (${data.reviews.length}/${data.total})`}
          </Button>
        )}
        {data.notices.map((notice) => (
          <NoticeRow key={`notice-${notice.id}`} notice={notice} onDone={refresh} onConfirmationEnded={onConfirmationEnded} />
        ))}
      </>
    );
  }

  return (
    <section
      aria-labelledby="admin-reviews-title"
      className="flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad"
    >
      <h1 id="admin-reviews-title" tabIndex={-1} className="text-title font-bold text-fg outline-none">
        경기 평가 검수
      </h1>
      {released && (
        <NoticeBox tone="neutral" title="블라인드를 해제했습니다">
          <p className="text-body text-fg-secondary">평가와 기존 반응이 다시 공개되었습니다.</p>
        </NoticeBox>
      )}
      {body}
      <RemoveReviewDialog target={target} onClose={() => setTarget(null)} returnTo="/admin" />
    </section>
  );
}

function Rows({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="flex flex-col gap-2">
      {items.map(([label, value]) => (
        <div key={label} className="flex gap-3 text-small">
          <dt className="shrink-0 whitespace-nowrap font-medium text-fg-secondary">{label}</dt>
          <dd className="min-w-0 flex-1 break-words text-fg-secondary">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

type Refusal = "error" | "changed" | "handled";

/** One request of a row: which button waits, and why it was refused. */
function useRowAction(onConfirmationEnded: () => void) {
  const [pending, setPending] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const run = async (name: string, path: string, body: unknown, done: () => Promise<unknown>) => {
    setPending(name);
    setRefusal(null);
    try {
      await memberRequest(() => apiFetch<null>(path, { method: "POST", body }));
      await done();
    } catch (caught) {
      if (caught instanceof DOMException && caught.name === "AbortError") return;
      if (confirmationRequired(caught)) onConfirmationEnded();
      else if (isApiError(caught) && caught.code === "REVIEW_GONE") setRefusal("handled");
      else if (isApiError(caught) && caught.code === "REVIEW_CHANGED") setRefusal("changed");
      else if (!(isApiError(caught) && caught.status === 401)) {
        setRefusal("error");
        // Signed out in another tab, or no longer the operator: the page follows the session.
        if (isApiError(caught) && caught.status === 404) void checkSession();
      }
    } finally {
      setPending(null);
    }
  };
  return { pending, refusal, run, clear: () => setRefusal(null) };
}

function HeldRow({
  review,
  now,
  onReleased,
  onRefresh,
  onRemove,
  onConfirmationEnded,
}: {
  review: HeldReview;
  /** When the list was read (no clock is read while drawing). */
  now: number;
  onReleased: () => Promise<unknown>;
  onRefresh: () => Promise<unknown>;
  onRemove: () => void;
  onConfirmationEnded: () => void;
}) {
  const { pending, refusal, run } = useRowAction(onConfirmationEnded);
  const title = matchTitle(review.match);
  const due = dueText(review.decideBy, now);
  const items: [string, ReactNode][] = [
    ["검수 이유", review.edited ? `작성자가 수정함 · ${review.holdReason}` : review.holdReason],
    ["검수 시각", `${formatDotMinute(review.heldSince)} KST`],
    ["확정 위반", `${review.violations}회`],
  ];
  if (due) items.push(["처리 기한", <span key="due" className="font-medium text-warning">{due}</span>]);

  return (
    <li className="flex flex-col gap-3 rounded-control border border-line p-4">
      <div className="flex items-start gap-3">
        <Link
          href={`/matches/${review.match.id}`}
          prefetch={false}
          className="min-w-0 flex-1 text-body font-bold text-fg hover:underline"
        >
          {title}
        </Link>
        <Badge tone="error">자동 블라인드</Badge>
      </div>
      <p className="text-body break-words whitespace-pre-line text-fg">{review.body}</p>
      <Rows items={items} />
      {refusal === "error" && (
        <NoticeBox tone="error" title="조치를 저장하지 못했습니다">
          <p className="text-body text-fg-secondary">평가 상태는 바뀌지 않았습니다. 다시 시도해 주세요.</p>
        </NoticeBox>
      )}
      {refusal === "changed" || refusal === "handled" ? (
        <NoticeBox tone="warning" title={refusal === "changed" ? "그 사이 내용이 바뀌었습니다" : "이미 처리된 평가입니다"}>
          <p className="text-body text-fg-secondary">
            {refusal === "changed"
              ? "이 조치는 적용하지 않았습니다. 목록을 새로고침해 바뀐 내용을 확인해 주세요."
              : "다른 화면에서 먼저 처리했습니다. 이 조치는 적용하지 않았습니다."}
          </p>
          <Button className="w-full max-w-[200px]" onClick={() => void onRefresh()}>
            목록 새로고침
          </Button>
        </NoticeBox>
      ) : (
        <div className="flex justify-end gap-2">
          <Button
            disabled={pending !== null}
            aria-label={`${title} 평가 블라인드 해제`}
            onClick={() => run("release", `/admin/reviews/${review.id}/release`, { version: review.version }, onReleased)}
          >
            {pending ? "처리 중…" : "블라인드 해제"}
          </Button>
          <Button variant="danger" disabled={pending !== null} aria-label={`${title} 평가 삭제`} onClick={onRemove}>
            삭제
          </Button>
        </div>
      )}
    </li>
  );
}

function NoticeRow({
  notice,
  onDone,
  onConfirmationEnded,
}: {
  notice: NoticeProblem;
  onDone: () => Promise<unknown>;
  onConfirmationEnded: () => void;
}) {
  const { pending, refusal, run, clear } = useRowAction(onConfirmationEnded);
  const unknown = notice.state === "unknown";
  const manual = notice.state === "manual";
  const path = `/admin/notices/${notice.id}`;
  return (
    <div className="flex flex-col gap-3 rounded-control border border-line p-4">
      <div className="flex items-start gap-3">
        <p className="min-w-0 flex-1 text-body font-bold text-fg">
          {notice.removals.map((removal) => removal.match).join(", ")}
        </p>
        <Badge tone="warning">안내 메일 확인 필요</Badge>
      </div>
      <p className="text-body text-fg">{noticeText(notice)}</p>
      <Rows
        items={[
          ["삭제 사유", [...new Set(notice.removals.map((removal) => removal.reason))].join(", ")],
          ["마지막 시도", notice.lastAttemptAt ? `${formatDotMinute(notice.lastAttemptAt)} KST` : "—"],
        ]}
      />
      {refusal && (
        <NoticeBox tone={refusal === "error" ? "error" : "warning"} title={refusal === "error" ? "조치를 저장하지 못했습니다" : manual ? "지금 내용을 보낸 것으로 확인되지 않았습니다" : "이미 처리된 메일입니다"}>
          <p className="text-body text-fg-secondary">
            {refusal === "error"
              ? "메일 상태는 바뀌지 않았습니다. 다시 시도해 주세요."
              : manual
                ? "notice-text로 내용을 본 적이 없거나 그 뒤에 횟수·제한이 바뀌었습니다. 목록을 새로고침하고 notice-text를 다시 실행해, 지금 내용으로 보낸 뒤 눌러 주세요."
                : "목록을 새로고침해 바뀐 상태를 확인해 주세요."}
          </p>
          {refusal !== "error" && (
            // The same notice can come back with other facts: its buttons return with it.
            <Button className="w-full max-w-[200px]" onClick={() => void onDone().then(clear)}>
              목록 새로고침
            </Button>
          )}
        </NoticeBox>
      )}
      {(!refusal || refusal === "error") && (
        <div className="flex justify-end gap-2">
          {(unknown || manual) && (
            <Button disabled={pending !== null} onClick={() => run("accepted", `${path}/accepted`, { facts: notice.facts }, onDone)}>
              {pending === "accepted" ? "처리 중…" : manual ? "직접 보냄" : "접수됨"}
            </Button>
          )}
          {!manual && (
            <Button
              disabled={pending !== null}
              onClick={() => run("retry", `${path}/retry`, { confirmedMissing: unknown, facts: notice.facts }, onDone)}
            >
              {pending === "retry" ? "처리 중…" : "다시 보내기"}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
