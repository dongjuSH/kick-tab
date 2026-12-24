"use client";

import { useRouter } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Button, ButtonLink } from "@/components/ui/Button";
import { StateMessage } from "@/components/ui/DataState";
import { apiFetch } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import type { EmailCodeSent, Member, SocialPending } from "@/lib/api/types";
import { AuthCard, Field, FormMessage } from "./AuthForm";
import { CodeTiming, HUMAN_CHECK_FAILED, useSecondClock, type SentCode } from "./EmailCodeStep";
import { loginHref, safeReturnTo } from "./returnTo";
import { NICKNAME_HINT, nicknameError, socialSignupStatus, type Confirmations } from "./rules";
import { checkSession } from "./session";
import { ConfirmationFields, NO_CONFIRMATIONS, SignupDone } from "./SignupParts";
import { useHumanCheck } from "./useHumanCheck";

type State =
  | { step: "loading" | "expired" | "unavailable" }
  | { step: "form" | "checking" | "failed"; signup: SocialPending };

/**
 * `/signup/social` (docs/social-login-plan.md §3): the first Kakao/Google sign-in. The address
 * comes from the provider and cannot be changed; a KickTab code is asked only when the
 * provider does not run that mailbox (D-2). The open sign-up (15 minutes) is known to the
 * server by an httpOnly cookie, so this page only asks what it is. All tabs share that cookie:
 * the form names the sign-up it was opened for, and is over once another tab started one. The review intent and the
 * unsent review text stayed in this tab.
 */
export function SocialSignupForm() {
  const router = useRouter();
  const [state, setState] = useState<State>({ step: "loading" });
  const [nickname, setNickname] = useState("");
  const [confirmations, setConfirmations] = useState<Confirmations>(NO_CONFIRMATIONS);
  const [code, setCode] = useState("");
  const [sent, setSent] = useState<SentCode | null>(null);
  const [pending, setPending] = useState<"check" | "send" | "join" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const { enabled: humanCheck, attach: attachHumanCheck, getToken } = useHumanCheck("code_signup");
  const clock = useSecondClock(sent !== null);
  const statusId = useId();

  useEffect(() => {
    const request = new AbortController();
    apiFetch<SocialPending>("/auth/social/pending", { signal: request.signal })
      .then(({ data }) => setState({ step: "form", signup: data }))
      .catch((caught) => {
        if (request.signal.aborted) return;
        const over = isApiError(caught) && (caught.status === 410 || caught.status === 404);
        setState({ step: over ? "expired" : "unavailable" });
      });
    return () => request.abort();
  }, []);

  if (state.step === "loading") {
    return (
      <AuthCard title="회원가입">
        <p role="status" className="text-body text-fg-secondary">
          가입 정보를 확인하고 있습니다.
        </p>
      </AuthCard>
    );
  }
  if (!("signup" in state)) {
    return (
      <AuthCard title="회원가입">
        <StateMessage
          tone="error"
          title={state.step === "expired" ? "가입 시간이 만료되었습니다" : "가입 정보를 불러오지 못했습니다"}
          description="로그인 화면에서 다시 시작해 주세요."
          action={
            <ButtonLink href="/login" variant="secondary" className="w-[200px]">
              로그인 화면으로
            </ButtonLink>
          }
        />
      </AuthCard>
    );
  }

  const { signup } = state;
  const returnTo = safeReturnTo(signup.returnTo);
  if (state.step !== "form") return <SignupDone phase={state.step} returnTo={returnTo} />;

  const now = Math.max(clock, sent?.sentAt ?? 0);
  const codeLive = sent !== null && now < sent.expiresAt;
  const status = socialSignupStatus({
    codeReady: !signup.codeRequired || (codeLive && /^[0-9]{6}$/.test(code)),
    nickname,
    confirmations,
  });

  /** An answer that ends this sign-up leaves the form; everything else is shown in it. */
  const fail = (caught: unknown, fallback: string) => {
    if (isApiError(caught) && caught.code === "SOCIAL_REFUSED") {
      router.replace(`${loginHref(returnTo)}&error=refused`);
      return;
    }
    if (isApiError(caught) && (caught.code === "SOCIAL_SIGNUP_EXPIRED" || caught.status === 404)) {
      setState({ step: "expired" });
      return;
    }
    setFieldErrors(isApiError(caught) ? caught.fieldErrors : {});
    setError(isApiError(caught) ? caught.message : fallback);
  };

  const send = async () => {
    setError(null);
    setFieldErrors({});
    let turnstileToken: string | undefined;
    if (humanCheck) {
      setPending("check");
      try {
        turnstileToken = await getToken();
      } catch {
        setError(HUMAN_CHECK_FAILED);
        setPending(null);
        return;
      }
    }
    setPending("send");
    try {
      const { data } = await apiFetch<EmailCodeSent>("/auth/social/code", {
        method: "POST",
        body: { signupId: signup.signupId, turnstileToken },
      });
      setSent({ sentAt: Date.now(), expiresAt: Date.parse(data.expiresAt), resendAt: Date.parse(data.resendAt) });
      setCode("");
    } catch (caught) {
      fail(caught, "인증번호를 보내지 못했습니다. 다시 시도해 주세요.");
    } finally {
      setPending(null);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!status.ready || pending) return;
    setPending("join");
    setError(null);
    setFieldErrors({});
    try {
      await apiFetch<Member>("/auth/social/complete", {
        method: "POST",
        body: {
          signupId: signup.signupId,
          nickname,
          agreements: confirmations,
          code: signup.codeRequired ? code : undefined,
        },
      });
    } catch (caught) {
      // The code was right and is remembered: only the nickname is asked again.
      if (isApiError(caught) && caught.code === "NICKNAME_TAKEN") {
        setState({ step: "form", signup: { ...signup, codeRequired: false } });
      }
      fail(caught, "가입하지 못했습니다. 다시 시도해 주세요.");
      setPending(null);
      return;
    }
    setState({ step: "checking", signup });
    if ((await checkSession()) === "member") router.replace(returnTo);
    else setState({ step: "failed", signup });
  };

  const provider = signup.provider === "kakao" ? "카카오" : "Google";
  return (
    <AuthCard title="회원가입" description="닉네임을 정하고 KickTab을 시작하세요.">
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate aria-describedby={statusId}>
        <Field
          label="이메일"
          hint={`${provider}에서 받은 이메일 · 변경할 수 없습니다.`}
          type="email"
          value={signup.email}
          readOnly
        />
        {signup.codeRequired && (
          <div className="flex flex-col gap-3">
            {sent ? (
              <Field
                label="인증번호 6자리"
                hint={<CodeTiming sent={sent} now={now} />}
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                placeholder="6자리 인증번호"
                value={code}
                onChange={(event) => {
                  setCode(event.target.value.replace(/[^0-9]/g, ""));
                  if (fieldErrors.code) setFieldErrors({ ...fieldErrors, code: "" });
                }}
                error={fieldErrors.code}
              />
            ) : (
              <p className="text-small text-fg-secondary">이 이메일로 받은 인증번호를 입력해야 가입할 수 있습니다.</p>
            )}
            <Button
              variant={sent ? "secondary" : "primary"}
              fullWidth
              disabled={pending !== null || (sent !== null && now < sent.resendAt)}
              onClick={send}
            >
              {pending === "check"
                ? "보안 확인 중…"
                : pending === "send"
                  ? "보내는 중…"
                  : sent
                    ? "인증번호 다시 받기"
                    : "인증번호 받기"}
            </Button>
            <p role="status" className="sr-only">
              {sent && pending === null && !error ? `${signup.email}로 인증번호를 보냈습니다.` : ""}
            </p>
            {/* Turnstile appears here only when Cloudflare needs an interaction. */}
            {humanCheck ? <div ref={attachHumanCheck} className="empty:hidden" /> : null}
          </div>
        )}
        <Field
          label="닉네임"
          hint={NICKNAME_HINT}
          placeholder="평가에 표시할 이름"
          autoComplete="nickname"
          maxLength={12}
          value={nickname}
          onChange={(event) => {
            setNickname(event.target.value);
            // A server answer (e.g. nickname taken) is for the old value only.
            if (fieldErrors.nickname) setFieldErrors({ ...fieldErrors, nickname: "" });
          }}
          error={fieldErrors.nickname || (nickname ? nicknameError(nickname) : null)}
        />
        <ConfirmationFields value={confirmations} onChange={setConfirmations} />
        {error && <FormMessage tone="error">{error}</FormMessage>}
        <Button type="submit" variant="primary" fullWidth disabled={!status.ready || pending !== null}>
          {pending === "join" ? "가입하는 중…" : "가입하기"}
        </Button>
        <p id={statusId} role="status" className="text-small text-fg-secondary">
          {status.message}
        </p>
      </form>
    </AuthCard>
  );
}
