"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/features/auth/AuthForm";
import { mmss, useSecondClock } from "@/features/auth/EmailCodeStep";
import { checkSession, memberRequest } from "@/features/auth/session";
import { apiFetch } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import type { AdminSession, EmailCodeSent } from "@/lib/api/types";
import { NoticeBox } from "./RemoveReviewDialog";

/**
 * 관리자 확인 (Figma 991:22687 · 991:22699, states 992:3311 · 992:3345 · 992:3399): a six-digit
 * code to the operator account's own address — ten minutes, again after one minute, five tries.
 */
export function AdminCodeCard({
  email,
  ended,
  onConfirmed,
}: {
  email: string;
  /** Opened again because the twelve hours were over. */
  ended: boolean;
  onConfirmed: (session: AdminSession) => void;
}) {
  const [sent, setSent] = useState<{ at: number; expiresAt: number; resendAt: number } | null>(null);
  const [code, setCode] = useState("");
  const [pending, setPending] = useState<"send" | "verify" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [locked, setLocked] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const clock = useSecondClock(sent !== null);
  const now = Math.max(clock, sent?.at ?? 0);
  const expired = sent !== null && now >= sent.expiresAt;
  const canResend = sent !== null && now >= sent.resendAt;

  // The pressed button gave way to the form, or was disabled while sending: type the code next.
  const sentAt = sent?.at;
  useEffect(() => {
    if (sentAt) form.current?.querySelector("input")?.focus();
  }, [sentAt]);

  const fail = (caught: unknown, fallback: string) => {
    if (caught instanceof DOMException && caught.name === "AbortError") return;
    // 401: the page itself shows that the login ended.
    if (isApiError(caught) && caught.status === 401) return;
    // 404: signed out in another tab, or no longer the operator. The page follows the session.
    if (isApiError(caught) && caught.status === 404) void checkSession();
    setLocked(isApiError(caught) && caught.code === "VERIFICATION_LOCKED");
    setError(isApiError(caught) ? caught.message : fallback);
  };

  const send = async () => {
    setPending("send");
    setError(null);
    try {
      const { data } = await memberRequest(() => apiFetch<EmailCodeSent>("/admin/session/code", { method: "POST" }));
      setSent({ at: Date.now(), expiresAt: Date.parse(data.expiresAt), resendAt: Date.parse(data.resendAt) });
      setCode("");
      setLocked(false);
    } catch (caught) {
      fail(caught, "인증 메일을 보내지 못했습니다. 잠시 후 다시 시도해 주세요.");
    } finally {
      setPending(null);
    }
  };

  const verify = async (event: FormEvent) => {
    event.preventDefault();
    if (pending || expired || locked) return;
    if (!/^[0-9]{6}$/.test(code)) {
      setError("인증번호 6자리 숫자를 입력해 주세요.");
      return;
    }
    setPending("verify");
    setError(null);
    try {
      const { data } = await memberRequest(() =>
        apiFetch<AdminSession>("/admin/session/verify", { method: "POST", body: { code } }),
      );
      onConfirmed(data);
    } catch (caught) {
      fail(caught, "인증번호를 확인하지 못했습니다.");
      setPending(null);
    }
  };

  const hint = !sent
    ? ""
    : locked
      ? "사용할 수 없는 인증번호입니다."
      : expired
        ? "인증번호가 만료되었습니다 · 다시 받아 주세요"
        : `남은 시간 ${mmss(sent.expiresAt - now)} · ${canResend ? "재발송 가능" : `${Math.ceil((sent.resendAt - now) / 1000)}초 뒤 재발송 가능`}`;

  return (
    <section
      aria-labelledby="admin-code-title"
      className="mx-auto flex w-full max-w-[440px] flex-col gap-4 rounded-card border border-line bg-surface p-4 lg:p-6"
    >
      <h1 id="admin-code-title" className="text-title font-bold text-fg">
        관리자 확인
      </h1>
      {!sent ? (
        <>
          {ended ? (
            <NoticeBox tone="warning" title="관리자 확인 시간이 끝났습니다">
              <p className="text-body text-fg-secondary">인증번호를 다시 확인하면 보던 화면으로 돌아갑니다.</p>
            </NoticeBox>
          ) : (
            <p className="text-body text-fg-secondary">
              관리 페이지에 들어가려면 관리자 메일로 받은 인증번호를 입력해 주세요.
            </p>
          )}
          <Button variant="primary" fullWidth disabled={pending !== null} onClick={send}>
            {pending === "send" ? "보내는 중…" : "인증번호 받기"}
          </Button>
          {error && (
            <p role="alert" className="text-small font-medium text-error">
              {error}
            </p>
          )}
        </>
      ) : (
        <form ref={form} onSubmit={verify} noValidate className="flex flex-col gap-4">
          <p className="text-body break-all text-fg-secondary">인증번호 전송: {email}</p>
          <Field
            label="인증번호 6자리"
            hint={<span aria-live="off">{hint}</span>}
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            placeholder="6자리 인증번호"
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/[^0-9]/g, ""))}
            error={error}
          />
          <Button type="submit" variant="primary" fullWidth disabled={pending !== null || expired || locked}>
            {pending === "verify" ? "확인 중…" : "인증번호 확인"}
          </Button>
          <Button variant="secondary" fullWidth disabled={pending !== null || !canResend} onClick={send}>
            {pending === "send" ? "보내는 중…" : "인증번호 다시 받기"}
          </Button>
        </form>
      )}
    </section>
  );
}
