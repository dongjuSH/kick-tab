import type { Metadata } from "next";
import { LEGAL_DOCUMENTS } from "@/features/legal/documents";
import { LegalPage } from "@/features/legal/LegalPage";

export const metadata: Metadata = { title: LEGAL_DOCUMENTS["privacy-consent"].title };

/** Legal document page (P-12): text from `content/legal`, see `LegalPage`. */
export default function PrivacyConsentPage() {
  return <LegalPage document="privacy-consent" />;
}
