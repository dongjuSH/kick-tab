import type { Metadata } from "next";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { PasswordResetForm } from "@/features/auth/PasswordResetForm";

// Not for search results (SEO C): a sign-in form or the reader's own page.
export const metadata: Metadata = pageMetadata({ title: "비밀번호 찾기", indexing: NOINDEX });

/** `/password-reset` (chat 02, AUTH-001 rule 4): email code → new password. */
export default function PasswordResetPage() {
  return <PasswordResetForm />;
}
