import type { Metadata } from "next";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { Suspense } from "react";
import { SignupForm } from "@/features/auth/SignupForm";

// Not for search results (SEO C): a sign-in form or the reader's own page.
export const metadata: Metadata = pageMetadata({ title: "회원가입", indexing: NOINDEX });

/** `/signup` (chat 02, AUTH-001). Keeps the login's returnTo/intent for after signup. */
export default function SignupPage() {
  return (
    <Suspense>
      <SignupForm />
    </Suspense>
  );
}
