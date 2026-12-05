import type { Metadata } from "next";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { Suspense } from "react";
import { LoginForm } from "@/features/auth/LoginForm";

// Not for search results (SEO C): a sign-in form or the reader's own page.
export const metadata: Metadata = pageMetadata({ title: "로그인", indexing: NOINDEX });

/** `/login?returnTo=&intent=` (chat 02, AUTH-002·005). The form reads the URL in Suspense. */
export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
