"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState, type ReactNode } from "react";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { cx } from "@/components/ui/cx";
import { checkSession, memberRequest } from "@/features/auth/session";
import { apiFetch } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import type { RemovalOutcome, RemovalReason } from "@/lib/api/types";
import { REASONS, doneText, predictText } from "./model";
import { confirmationRequired } from "./queries";

/** The review as the operator read it: `version` is sent back, so a changed text is refused. */
export interface RemovalTarget {
  id: number;
  version: number;
  title: string;
  body: string;
}

type Stop = "changed" | "confirm" | "login";

/** A short notice inside a card or dialog (Figma 992:3456 · 992:3530). */
export function NoticeBox({
  tone,
  title,
  children,
}: {
  tone: "error" | "warning" | "neutral";
  title: string;
  children?: ReactNode;
}) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cx(
        "flex flex-col gap-2 rounded-control p-4",
        tone === "error" ? "bg-error-bg" : tone === "warning" ? "bg-warning-bg" : "bg-subtle",
      )}
    >
      <p className={cx("text-label font-bold", tone === "error" ? "text-error" : "text-fg")}>{title}</p>
      {children}
    </div>
  );
}

/**
 * 경기 평가 삭제 (Figma 987:22213 · 987:22350, finished 987:22288): the review, one of the six
 * reasons of the terms, and what this deletion will do — asked from the server when the dialog
 * opens. Deleting, counting and the waiting mail are one server action. Used on the operator's
 * page and beside the reviews of a match.
 */
export function RemoveReviewDialog({
  target,
  onClose,
  returnTo,
}: {
  target: RemovalTarget | null;
  onClose: () => void;
  /** Where the code step comes back to when the twelve hours are over. */
  returnTo: string;
}) {
  // The closing dialog keeps its last content until it is gone.
  const [last, setLast] = useState<RemovalTarget | null>(null);
  if (target && target !== last) setLast(target);
  const [finished, setFinished] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const close = () => {
    if (!saving) onClose();
  };
  const done = last !== null && finished === last.id;
  return (
    <Dialog
      open={target !== null}
      onClose={close}
      title={done ? "평가를 삭제했습니다" : "경기 평가 삭제"}
      layout="responsive"
      width={480}
      sheetInset
      closeDisabled={saving}
    >
      {last && (
        <RemovalForm
          key={`${last.id}:${last.version}`}
          target={last}
          saving={saving}
          onSaving={setSaving}
          onFinished={() => setFinished(last.id)}
          onClose={close}
          returnTo={returnTo}
        />
      )}
    </Dialog>
  );
}

function RemovalForm({
  target,
  saving,
  onSaving,
  onFinished,
  onClose,
  returnTo,
}: {
  target: RemovalTarget;
  saving: boolean;
  onSaving: (saving: boolean) => void;
  onFinished: () => void;
  onClose: () => void;
  returnTo: string;
}) {
  const queryClient = useQueryClient();
  const group = useId();
  const [reason, setReason] = useState<RemovalReason | null>(null);
  const [preview, setPreview] = useState<RemovalOutcome | null>(null);
  const [outcome, setOutcome] = useState<RemovalOutcome | null>(null);
  const [stop, setStop] = useState<Stop | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  /** Refusals that end this dialog; anything else can be tried again. */
  const stopOf = (caught: unknown): Stop | null => {
    if (confirmationRequired(caught)) return "confirm";
    if (!isApiError(caught)) return null;
    if (caught.status === 401) return "login";
    // A plain 404: signed out in another tab, or no longer the operator.
    if (caught.status === 404 && caught.code !== "REVIEW_GONE") void checkSession();
    return caught.status === 404 || caught.code === "REVIEW_CHANGED" ? "changed" : null;
  };

  useEffect(() => {
    const controller = new AbortController();
    memberRequest(() =>
      apiFetch<RemovalOutcome>(`/admin/reviews/${target.id}/removal`, { signal: controller.signal }),
    ).then(
      ({ data }) => setPreview(data),
      (caught: unknown) => {
        if (controller.signal.aborted) return;
        const found = stopOf(caught);
        if (found) setStop(found);
        else setError("위반 횟수를 확인하지 못했습니다. 다시 시도해 주세요.");
      },
    );
    return () => controller.abort();
  }, [target.id, attempt]);

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.me.adminReviews() }),
      queryClient.invalidateQueries({ queryKey: ["matches", "reviews"] }),
    ]);

  const remove = async () => {
    if (!reason || saving) return;
    onSaving(true);
    setError(null);
    try {
      const { data } = await memberRequest(() =>
        apiFetch<RemovalOutcome>(`/admin/reviews/${target.id}/removal`, {
          method: "POST",
          body: { version: target.version, reason },
        }),
      );
      setOutcome(data);
      onFinished();
      void refresh();
    } catch (caught) {
      const found = stopOf(caught);
      if (found) setStop(found);
      else setError("평가를 삭제하지 못했습니다. 다시 시도해 주세요.");
    } finally {
      onSaving(false);
    }
  };

  if (outcome) {
    return (
      <>
        <p role="status" className="text-body text-fg-secondary">
          {doneText(outcome)}
        </p>
        {outcome.notice && (
          <>
            <p className="text-label font-bold text-fg">보낼 내용</p>
            <p className="rounded-control bg-subtle p-4 text-body break-words whitespace-pre-line text-fg">
              {outcome.notice}
            </p>
          </>
        )}
        <Button variant="primary" fullWidth onClick={onClose}>
          닫기
        </Button>
      </>
    );
  }

  if (stop === "changed") {
    return (
      <>
        <NoticeBox tone="warning" title="평가를 삭제하지 않았습니다">
          <p className="text-body text-fg-secondary">
            그 사이 본문이 바뀌었거나 이미 처리된 평가입니다. 새로 확인한 뒤 다시 시도해 주세요.
          </p>
        </NoticeBox>
        <Button
          variant="primary"
          fullWidth
          onClick={() => {
            void refresh();
            onClose();
          }}
        >
          닫고 새로고침
        </Button>
      </>
    );
  }

  if (stop) {
    const search = new URLSearchParams({ returnTo });
    return (
      <>
        <NoticeBox tone="warning" title={stop === "confirm" ? "관리자 확인 시간이 끝났습니다" : "로그인이 만료되었습니다"}>
          <p className="text-body text-fg-secondary">
            {stop === "confirm"
              ? "인증번호를 다시 확인하면 보던 화면으로 돌아갑니다."
              : "다시 로그인하고 인증번호를 확인하면 보던 화면으로 돌아옵니다. 삭제는 처음부터 다시 확인합니다."}
          </p>
        </NoticeBox>
        <ButtonLink
          variant="primary"
          fullWidth
          href={stop === "confirm" ? `/admin?${search}` : `/login?${search}`}
          onClick={onClose}
        >
          {stop === "confirm" ? "관리자 확인" : "다시 로그인"}
        </ButtonLink>
      </>
    );
  }

  return (
    <>
      <div className="flex flex-col gap-2 rounded-control bg-subtle p-4">
        <p className="text-label font-bold text-fg">{target.title}</p>
        <p className="text-body break-words whitespace-pre-line text-fg-secondary">{target.body}</p>
      </div>
      <fieldset disabled={saving} className="flex min-w-0 flex-col">
        <legend className="pb-1 text-label font-bold text-fg">삭제 사유</legend>
        {REASONS.map(({ value, label }) => (
          <label key={value} className="flex min-h-11 cursor-pointer items-center gap-3 text-body text-fg">
            <input
              type="radio"
              name={group}
              value={value}
              checked={reason === value}
              onChange={() => setReason(value)}
              className="size-[18px] shrink-0 accent-action"
            />
            <span className={cx(reason === value && "font-bold")}>{label}</span>
          </label>
        ))}
      </fieldset>
      <p role="status" className="text-small text-fg-secondary">
        {preview ? predictText(preview) : error ? "삭제하면 되돌릴 수 없습니다." : "위반 횟수를 확인하고 있습니다."}
      </p>
      {error && (
        <p role="alert" className="text-small font-medium text-error">
          {error}
        </p>
      )}
      <div className="grid grid-cols-2 gap-2">
        <Button variant="secondary" disabled={saving} onClick={onClose}>
          취소
        </Button>
        {preview || !error ? (
          <Button variant="danger" disabled={!reason || !preview || saving} onClick={remove} aria-busy={saving || undefined}>
            {saving ? "삭제 중…" : "삭제"}
          </Button>
        ) : (
          <Button
            variant="secondary"
            onClick={() => {
              setError(null);
              setAttempt((n) => n + 1);
            }}
          >
            다시 확인
          </Button>
        )}
      </div>
    </>
  );
}
