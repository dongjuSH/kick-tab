import type { Metadata } from "next";
import { Suspense } from "react";
import { Inter, Noto_Sans_KR } from "next/font/google";
import { Analytics } from "@/components/common/Analytics";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { FeedbackProvider } from "@/features/feedback/FeedbackProvider";
import { BRAND, HOME_DESCRIPTION, HOME_TITLE, SITE_NAME, SITE_ORIGIN } from "@/lib/seo/metadata";
import { Providers } from "./providers";
import "./globals.css";

const notoSansKr = Noto_Sans_KR({
  variable: "--font-noto-sans-kr",
  weight: ["400", "500", "700"],
  subsets: ["latin"],
  display: "swap",
});

// Wordmark only (Figma logo uses Inter Bold).
const inter = Inter({
  variable: "--font-inter",
  weight: ["700"],
  subsets: ["latin"],
  display: "swap",
});

/**
 * Site-wide defaults (SEO C). Every page sets its own title, description and Open Graph through
 * `pageMetadata`; no canonical here, so a page that states none never inherits the main
 * page's. Search console ownership tags come from the server's environment at build time
 * (values the user enters; empty → no tag).
 */
export const metadata: Metadata = {
  title: { default: HOME_TITLE, template: `%s | ${BRAND}` },
  description: HOME_DESCRIPTION,
  applicationName: "KickTab",
  // Shared links (KakaoTalk, messengers) show app/opengraph-image.png; its address must be
  // absolute (2026-12-04 사용자 요청).
  metadataBase: new URL(SITE_ORIGIN),
  openGraph: { type: "website", siteName: SITE_NAME, locale: "ko_KR", title: HOME_TITLE, description: HOME_DESCRIPTION },
  twitter: { card: "summary_large_image", title: HOME_TITLE, description: HOME_DESCRIPTION },
  verification: {
    google: process.env.GOOGLE_SITE_VERIFICATION || undefined,
    other: process.env.NAVER_SITE_VERIFICATION
      ? { "naver-site-verification": process.env.NAVER_SITE_VERIFICATION }
      : undefined,
  },
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="ko" className={`${notoSansKr.variable} ${inter.variable} h-full`}>
      <body className="flex min-h-full flex-col">
        <Providers>
          <FeedbackProvider>
            <SiteHeader />
            <main id="main" className="flex flex-1 flex-col">
              {children}
            </main>
            <SiteFooter />
          </FeedbackProvider>
        </Providers>
        <Suspense fallback={null}>
          <Analytics />
        </Suspense>
      </body>
    </html>
  );
}
