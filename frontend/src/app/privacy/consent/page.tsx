import type { Metadata } from "next";
import { LEGAL_DOCUMENTS, legalMetadata } from "@/features/legal/documents";
import { LegalPage } from "@/features/legal/LegalPage";

export const metadata: Metadata = legalMetadata(LEGAL_DOCUMENTS["privacy-consent"]);

/** Legal document page (P-12): text from `content/legal`, see `LegalPage`. */
export default function PrivacyConsentPage() {
  return <LegalPage document="privacy-consent" />;
}
