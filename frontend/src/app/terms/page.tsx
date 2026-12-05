import type { Metadata } from "next";
import { LEGAL_DOCUMENTS, legalMetadata } from "@/features/legal/documents";
import { LegalPage } from "@/features/legal/LegalPage";

export const metadata: Metadata = legalMetadata(LEGAL_DOCUMENTS["terms"]);

/** Legal document page (P-12): text from `content/legal`, see `LegalPage`. */
export default function TermsPage() {
  return <LegalPage document="terms" />;
}
