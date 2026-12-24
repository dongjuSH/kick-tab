/**
 * Kakao / Google sign-in: where the buttons go and what `/login?error=` says
 * (docs/social-login-plan.md §3·§4). The server decides everything else.
 */
export type SocialProvider = "kakao" | "google";

const ERRORS: Record<string, { tone: "error" | "info"; text: string }> = {
  // The same words whatever the reason: an existing account is not given away (D-1).
  refused: { tone: "error", text: "이 방식으로 계속할 수 없습니다. 이전에 사용한 로그인 방법을 선택해 주세요." },
  no_email: {
    tone: "error",
    text: "확인된 이메일을 받지 못해 가입할 수 없습니다. 카카오·Google 계정의 이메일을 확인하거나 이메일로 가입해 주세요.",
  },
  cancelled: { tone: "info", text: "로그인을 취소했습니다." },
  provider: { tone: "error", text: "카카오·Google 로그인을 완료하지 못했습니다. 잠시 후 다시 시도해 주세요." },
  expired: { tone: "error", text: "가입 시간이 만료되었습니다. 처음부터 다시 시도해 주세요." },
  withdrawing: { tone: "info", text: "탈퇴를 처리하고 있습니다. 완료되면 계정 정보가 삭제됩니다." },
};

/** The notice for `/login?error=`; an unknown value shows nothing. */
export function socialError(value: string | null | undefined): { tone: "error" | "info"; text: string } | null {
  return value && Object.hasOwn(ERRORS, value) ? ERRORS[value] : null;
}

/** A page move, not a request: the provider's sign-in page opens from here. */
export function socialStartHref(provider: SocialProvider, returnTo: string): string {
  return `/api/v1/auth/${provider}/start?${new URLSearchParams({ returnTo })}`;
}

/** Link between the login and signup pages: keeps returnTo/intent, drops an old error. */
export function withoutError(search: string): string {
  const params = new URLSearchParams(search);
  params.delete("error");
  const rest = params.toString();
  return rest ? `?${rest}` : "";
}
