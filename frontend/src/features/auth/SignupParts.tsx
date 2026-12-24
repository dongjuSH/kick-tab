import { Button, ButtonLink } from "@/components/ui/Button";
import { StateMessage } from "@/components/ui/DataState";
import { LegalLink } from "@/features/legal/LegalLink";
import type { LegalDocumentId } from "@/features/legal/documents";
import { AuthCard } from "./AuthForm";
import { loginHref } from "./returnTo";
import type { Confirmations } from "./rules";

/** What the email and the Kakao/Google signup pages share. */

export const NO_CONFIRMATIONS: Confirmations = {
  termsOfService: false,
  privacyCollection: false,
  age14OrOlder: false,
};

const CONFIRMATIONS: { key: keyof Confirmations; label: string; document?: LegalDocumentId }[] = [
  { key: "termsOfService", label: "[필수] 서비스 이용약관 동의", document: "terms" },
  { key: "privacyCollection", label: "[필수] 개인정보 수집·이용 동의", document: "privacy-consent" },
  { key: "age14OrOlder", label: "[필수] 만 14세 이상입니다" },
];

/** The three required confirmations (Figma 637:7298). */
export function ConfirmationFields({
  value,
  onChange,
}: {
  value: Confirmations;
  onChange: (value: Confirmations) => void;
}) {
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="sr-only">필수 확인</legend>
      {CONFIRMATIONS.map(({ key, label, document }) => (
        // '보기' sits at the end of its own row, a link-looking target (2026-12-04 검수: on
        // a line of its own under the box it read as loose grey text).
        <div key={key} className="flex items-center justify-between gap-2">
          <label className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-2 text-body text-fg lg:min-h-6">
            <input
              type="checkbox"
              className="size-4 accent-[var(--kt-text-primary)]"
              checked={value[key]}
              onChange={(event) => onChange({ ...value, [key]: event.target.checked })}
            />
            {label}
          </label>
          {document && (
            <LegalLink
              document={document}
              className="inline-flex min-h-11 shrink-0 items-center px-1 text-small text-fg-secondary underline underline-offset-2 hover:text-action lg:min-h-6"
            />
          )}
        </div>
      ))}
    </fieldset>
  );
}

/** The account exists; the session is being confirmed (62:1177) or could not be (62:1306). */
export function SignupDone({ phase, returnTo }: { phase: "checking" | "failed"; returnTo: string }) {
  return (
    <AuthCard title="회원가입 완료" description="계정이 생성되었습니다.">
      {phase === "checking" ? (
        <StateMessage
          title="자동 로그인 확인 중"
          description="로그인 상태를 확인하고 있습니다. 잠시만 기다려 주세요."
          action={
            <Button variant="primary" fullWidth disabled>
              자동 로그인 확인 중
            </Button>
          }
        />
      ) : (
        <StateMessage
          tone="error"
          title="자동 로그인을 완료하지 못했습니다"
          description="다시 가입하지 않고 생성된 계정으로 로그인해 주세요."
          action={
            <ButtonLink href={loginHref(returnTo)} variant="secondary" className="w-[200px]">
              로그인하기
            </ButtonLink>
          }
        />
      )}
      <ButtonLink href="/" variant="text">
        경기 일정 보기
      </ButtonLink>
    </AuthCard>
  );
}
