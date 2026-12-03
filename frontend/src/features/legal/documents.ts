/**
 * Terms and privacy documents (P-12). The text lives in `frontend/content/legal/<source>` and the pages
 * (`app/terms`, `app/privacy`, `app/privacy/consent`) render it at build time (`LegalPage`).
 * Until published every link shows '준비 중' and the pages exist only in development. On
 * release: fill the effective date and version in the drafts, set `published: true` here and
 * change the backend `TERMS_VERSION` from "draft" to that version — the signup '보기' and the
 * footer then open them from the same place without other changes.
 */
export type LegalDocumentId = "terms" | "privacy" | "privacy-consent";

export const LEGAL_DOCUMENTS: Record<
  LegalDocumentId,
  { title: string; href: string; published: boolean; source: string }
> = {
  terms: { title: "서비스 이용약관", href: "/terms", published: false, source: "terms-of-service.md" },
  privacy: { title: "개인정보처리방침", href: "/privacy", published: false, source: "privacy-policy.md" },
  "privacy-consent": {
    title: "개인정보 수집·이용 동의",
    href: "/privacy/consent",
    published: false,
    source: "privacy-consent.md",
  },
};
