import type { Metadata } from "next";
import { Suspense } from "react";
import { Inter, Noto_Sans_KR } from "next/font/google";
import { Analytics } from "@/components/common/Analytics";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SiteHeader } from "@/components/layout/SiteHeader";
import { FeedbackProvider } from "@/features/feedback/FeedbackProvider";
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

export const metadata: Metadata = {
  title: {
    default: "KickTab - 해외 축구의 모든 순간, 한 탭에서",
    template: "%s | KickTab",
  },
  description: "해외 축구 경기 일정·결과·순위·뉴스를 한 곳에서 확인하세요.",
  applicationName: "KickTab",
  // Shared links (KakaoTalk, messengers) show app/opengraph-image.png; its address must be
  // absolute (2026-12-04 사용자 요청).
  metadataBase: new URL("https://kicktab.app"),
  openGraph: {
    type: "website",
    siteName: "KickTab",
    locale: "ko_KR",
    title: "KickTab - 해외 축구의 모든 순간, 한 탭에서",
    description: "해외 축구 경기 일정·결과·순위·뉴스를 한 곳에서 확인하세요.",
  },
  twitter: { card: "summary_large_image" },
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
