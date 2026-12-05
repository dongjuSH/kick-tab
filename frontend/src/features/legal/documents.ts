/**
 * Terms and privacy documents (P-12). The text lives in `frontend/content/legal/<source>` and the pages
 * (`app/terms`, `app/privacy`, `app/privacy/consent`) render it at build time (`LegalPage`).
 * Published 2026-12-03 (version 2026-12-03). An unpublished document shows '준비 중' links and
 * exists only in development. A new version: change the documents' date and version and the
 * backend `TERMS_VERSION` together.
 */
import type { Metadata } from "next";
import { NOINDEX, pageMetadata } from "@/lib/seo/metadata";

export type LegalDocumentId = "terms" | "privacy" | "privacy-consent";

export interface LegalDocument {
  title: string;
  href: string;
  published: boolean;
  source: string;
}

export const LEGAL_DOCUMENTS: Record<LegalDocumentId, LegalDocument> = {
  terms: { title: "서비스 이용약관", href: "/terms", published: true, source: "terms-of-service.md" },
  privacy: { title: "개인정보처리방침", href: "/privacy", published: true, source: "privacy-policy.md" },
  "privacy-consent": {
    title: "개인정보 수집·이용 동의",
    href: "/privacy/consent",
    published: true,
    source: "privacy-consent.md",
  },
};

/** A published document is its own page in search results; an unpublished one is not (SEO C). */
export function legalMetadata(document: LegalDocument): Metadata {
  return pageMetadata({
    title: document.title,
    description: `킥탭(KickTab) ${document.title}입니다.`,
    indexing: document.published ? { canonical: document.href, index: true } : NOINDEX,
  });
}
