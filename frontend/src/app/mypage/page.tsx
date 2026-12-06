import type { Metadata } from "next";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";
import { MyPage } from "@/features/mypage/MyPage";

// Not for search results (SEO C): a sign-in form or the reader's own page.
export const metadata: Metadata = pageMetadata({ title: "마이페이지", indexing: NOINDEX });

/**
 * `/mypage` (chat 09): member-only page; the session decides what is drawn (client). Like the
 * other pages the visible page starts with its content (no title or intro, 2026-11-25); the
 * page heading stays for screen readers.
 */
export default function MyPagePage() {
  return (
    <div className="kt-container flex-1 py-4 lg:pt-8 lg:pb-12">
      <h1 className="sr-only">마이페이지</h1>
      <MyPage />
    </div>
  );
}
