import Link from "next/link";
import { FeedbackButton } from "@/features/feedback/FeedbackButton";
import { CookieSettingsButton } from "@/features/legal/CookieSettings";
import { LegalLink } from "@/features/legal/LegalLink";
import type { LegalDocumentId } from "@/features/legal/documents";
import { siteOperator } from "@/lib/site";

// Terms and privacy are drafts (P-12, content/legal): LegalLink shows them as text marked
// "준비 중" and turns them into links once `features/legal/documents.ts` publishes them.
const POLICY_ITEMS: { label: string; document?: LegalDocumentId; href?: string; emphasis?: boolean; cookies?: boolean }[] = [
  { label: "이용약관", document: "terms" },
  { label: "개인정보처리방침", document: "privacy", emphasis: true },
  // Statistics refusal on every device (user decision 2026-12-02; no Figma screen yet).
  { label: "쿠키 설정", cookies: true },
  // Rights notice and the credit of every shown photo (image decision 2026-12-01).
  { label: "이미지 출처", href: "/image-credits" },
  { label: "문의" },
];

// Data source line (Figma). The news provider is not named on screen (2026-12-03): Brave's
// API terms make attribution optional and allow only "POWERED BY BRAVE" with its logo, so
// the news source stays in the terms of service (article 5) and each card names its press.
const SOURCES = "데이터 API-Football";
// Unofficial-service notice (image decision 2026-12-01, Figma proposal 815:20938). It does not
// claim a license or a waiver; the details are on '이미지 출처'.
const RIGHTS_NOTICE =
  "KickTab은 각 구단·리그와 관계없는 비공식 서비스이며, 구단 엠블럼과 상표의 권리는 각 권리자에게 있습니다.";

/**
 * Operator line. Until the service is public the design's notice is shown; real details come
 * from settings (SITE_OPERATOR_*) once they exist.
 */
function operatorText(): string {
  const { name, representative, email, address } = siteOperator;
  // The name always carries its label (2026-12-04 검수: the server's value is the bare name).
  const operator = name && (name.startsWith("운영자") ? name : `운영자 ${name}`);
  const parts = [operator, representative && `대표 ${representative}`, email && `문의 ${email}`, address];
  return parts.some(Boolean) ? parts.filter(Boolean).join(" · ") : "운영자 정보는 서비스 공개 전에 안내합니다.";
}

/**
 * Global footer without a logo (COM-003, Figma 304:3823). Desktop: policies·문의 left and
 * 의견 보내기 right, then under a divider the operator notice·sources left and the copyright
 * right. Mobile stacks policies → 의견 보내기 → operator·sources → copyright.
 */
export function SiteFooter() {
  return (
    <footer className="border-t border-line bg-surface">
      <div className="kt-container flex flex-col gap-3 py-5 text-small">
        <div className="flex flex-col items-start gap-3 lg:flex-row lg:items-center">
          <ul aria-label="서비스 정책과 문의" className="flex flex-wrap items-center gap-x-4 gap-y-1 whitespace-nowrap text-fg-secondary lg:flex-1">
            {POLICY_ITEMS.map((item) => (
              <li key={item.label} className={item.emphasis ? "font-bold" : undefined}>
                {item.cookies ? (
                  <CookieSettingsButton />
                ) : item.document ? (
                  <LegalLink document={item.document} label={item.label} />
                ) : item.href ? (
                  <Link href={item.href} className="hover:underline">
                    {item.label}
                  </Link>
                ) : siteOperator.email ? (
                  // 문의 opens a mail to the operator once the address is set (SITE_OPERATOR_EMAIL).
                  <a href={`mailto:${siteOperator.email}`} className="hover:underline">
                    {item.label}
                  </a>
                ) : (
                  <span title="준비 중">{item.label}</span>
                )}
              </li>
            ))}
          </ul>
          <FeedbackButton className="w-[120px]" />
        </div>
        <hr className="border-line" />
        <div className="flex flex-col gap-2 lg:flex-row lg:items-end lg:gap-6">
          <div className="flex flex-col gap-1 lg:flex-1">
            <p className="text-fg-secondary">{operatorText()}</p>
            <p className="text-fg-muted">{SOURCES}</p>
            <p className="text-fg-muted">{RIGHTS_NOTICE}</p>
          </div>
          <p className="text-fg-muted lg:text-right">© 2026 KickTab. All rights reserved.</p>
        </div>
      </div>
    </footer>
  );
}
