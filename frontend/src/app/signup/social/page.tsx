import type { Metadata } from "next";
import { SocialSignupForm } from "@/features/auth/SocialSignupForm";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";

// Not for search results (SEO C): a sign-in form or the reader's own page.
export const metadata: Metadata = pageMetadata({ title: "회원가입", indexing: NOINDEX });

/** `/signup/social`: the first Kakao/Google sign-in lands here from the API's callback. */
export default function SocialSignupPage() {
  return <SocialSignupForm />;
}
