"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";
import { apiFetch } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import type { Member } from "@/lib/api/types";
import { AuthCard, Field, FormMessage } from "./AuthForm";
import { EmailCodeStep, type Verified } from "./EmailCodeStep";
import { rememberReviewIntent, reviewIntent, safeReturnTo } from "./returnTo";
import {
  NICKNAME_HINT,
  PASSWORD_HINT,
  nicknameError,
  passwordFieldErrors,
  signupStatus,
  type Confirmations,
} from "./rules";
import { checkSession, useAuth } from "./session";
import { ConfirmationFields, NO_CONFIRMATIONS, SignupDone } from "./SignupParts";
import { SocialButtons } from "./SocialButtons";

type Phase = "form" | "checking" | "failed";

/**
 * Email signup (AUTH-001, Figma 52:2387 / 52:2545, confirmations 637:7298). Signup stays
 * disabled until the email is verified, the inputs follow P-04 and all three required
 * confirmations are ticked (none is ticked at first). Account created ≠ signed in: the
 * member state appears only after GET /auth/me confirms the session (Figma 62:1177 checking,
 * 62:1306 failed).
 */
export function SignupForm() {
  const router = useRouter();
  const params = useSearchParams();
  const auth = useAuth();
  const returnTo = safeReturnTo(params.get("returnTo"));
  const intent = reviewIntent(params.get("intent"));
  const [verified, setVerified] = useState<Verified | null>(null);
  // Figma 134:5398 · 134:5623: the social buttons belong to the first step only.
  const [codeSent, setCodeSent] = useState(false);
  // Remounts the email/code step so a later signup on this kept page starts empty.
  const [flow, setFlow] = useState(0);
  const [nickname, setNickname] = useState("");
  const [password, setPassword] = useState("");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [confirmations, setConfirmations] = useState<Confirmations>(NO_CONFIRMATIONS);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [phase, setPhase] = useState<Phase>("form");
  const statusId = useId();

  // Signed in already (not by this form): signup is not needed.
  useEffect(() => {
    if (auth.status === "member" && phase === "form" && !pending) router.replace(returnTo);
  }, [auth.status, phase, pending, returnTo, router]);

  const status = signupStatus({ verified: verified !== null, nickname, password, passwordConfirm, confirmations });
  const local = passwordFieldErrors(password, passwordConfirm);
  const nicknameMessage = fieldErrors.nickname || (nickname ? nicknameError(nickname) : null);

  const confirmSession = async () => {
    setPhase("checking");
    if ((await checkSession()) === "member") {
      if (intent !== null) rememberReviewIntent(intent);
      // Next keeps visited pages alive: a later visit starts a new, empty signup.
      setPhase("form");
      setVerified(null);
      setCodeSent(false);
      setFlow((n) => n + 1);
      setNickname("");
      setPassword("");
      setPasswordConfirm("");
      setConfirmations(NO_CONFIRMATIONS);
      router.replace(returnTo);
    } else {
      setPhase("failed");
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!status.ready || !verified || pending) return;
    setPending(true);
    setError(null);
    setFieldErrors({});
    try {
      await apiFetch<Member>("/auth/signup", {
        method: "POST",
        body: {
          email: verified.email,
          verificationToken: verified.token,
          nickname,
          password,
          passwordConfirm,
          agreements: confirmations,
        },
      });
    } catch (caught) {
      if (isApiError(caught)) {
        setFieldErrors(caught.fieldErrors);
        setError(caught.message);
        // The verification expired or was used: the email must be verified again.
        if (caught.code === "VERIFICATION_INVALID") setVerified(null);
      } else {
        setError("가입하지 못했습니다. 다시 시도해 주세요.");
      }
      setPending(false);
      return;
    }
    setPending(false);
    await confirmSession();
  };

  if (phase !== "form") return <SignupDone phase={phase} returnTo={returnTo} />;

  return (
    <AuthCard title="회원가입" description="이메일을 인증하고 KickTab을 시작하세요.">
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate aria-describedby={statusId}>
        <EmailCodeStep
          key={flow}
          purpose="signup"
          verified={verified}
          onVerified={setVerified}
          onSent={() => setCodeSent(true)}
        />
        <Field
          label="닉네임"
          hint={NICKNAME_HINT}
          placeholder="평가에 표시할 이름"
          autoComplete="nickname"
          maxLength={12}
          disabled={!verified}
          value={nickname}
          onChange={(event) => {
            setNickname(event.target.value);
            // A server answer (e.g. nickname taken) is for the old value only.
            if (fieldErrors.nickname) setFieldErrors({ ...fieldErrors, nickname: "" });
          }}
          error={nicknameMessage}
        />
        <Field
          label="비밀번호"
          hint={PASSWORD_HINT}
          type="password"
          placeholder="비밀번호 입력"
          autoComplete="new-password"
          maxLength={64}
          disabled={!verified}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldErrors.password ?? local.password}
        />
        <Field
          label="비밀번호 확인"
          type="password"
          placeholder="비밀번호 다시 입력"
          autoComplete="new-password"
          maxLength={64}
          disabled={!verified}
          value={passwordConfirm}
          onChange={(event) => setPasswordConfirm(event.target.value)}
          error={fieldErrors.passwordConfirm ?? local.confirm}
        />
        <ConfirmationFields value={confirmations} onChange={setConfirmations} />
        {error && <FormMessage tone="error">{error}</FormMessage>}
        <Button type="submit" variant="primary" fullWidth disabled={!status.ready || pending}>
          {pending ? "가입하는 중…" : "가입하기"}
        </Button>
        <p id={statusId} role="status" className="text-small text-fg-secondary">
          {status.message}
        </p>
      </form>
      {!verified && !codeSent && <SocialButtons returnTo={returnTo} intent={intent} />}
    </AuthCard>
  );
}
