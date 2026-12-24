"use client";

import { useQuery } from "@tanstack/react-query";
import { Google_Sans } from "next/font/google";
import Image from "next/image";
import { useEffect, useState, type ReactNode } from "react";
import { cx } from "@/components/ui/cx";
import { LegalLink } from "@/features/legal/LegalLink";
import { apiFetch } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { SocialOptions } from "@/lib/api/types";
import { rememberReviewIntent } from "./returnTo";
import { socialStartHref, type SocialProvider } from "./social";

// Google's button guideline asks for Google Sans Medium 14/20. It has no Hangul: those
// letters fall back to the site font.
const googleSans = Google_Sans({
  weight: "500",
  subsets: ["latin"],
  display: "swap",
  preload: false,
  fallback: ["Noto Sans KR", "sans-serif"],
});

/**
 * Kakao / Google sign-in (P-02, Figma 637:7272; looks follow each provider's own guideline,
 * so the colours are the same in both themes). Shown only while the server's switch is on.
 * Pressing one leaves the page for the provider; a review intent waits in this tab, like
 * the unsent review text already does.
 */
export function SocialButtons({ returnTo, intent }: { returnTo: string; intent: number | null }) {
  const options = useQuery({
    queryKey: queryKeys.auth.socialOptions,
    queryFn: async ({ signal }) => (await apiFetch<SocialOptions>("/auth/social/options", { signal })).data,
  });
  const [moving, setMoving] = useState<SocialProvider | null>(null);

  // Back from the provider's page: the browser may show this page as it was left.
  useEffect(() => {
    const reset = () => setMoving(null);
    window.addEventListener("pageshow", reset);
    return () => window.removeEventListener("pageshow", reset);
  }, []);

  if (!options.data?.enabled) return null;

  const button = (provider: SocialProvider, look: string, icon: ReactNode, label: string) => (
    <a
      href={socialStartHref(provider, returnTo)}
      aria-disabled={moving !== null || undefined}
      onClick={(event) => {
        if (moving) {
          event.preventDefault();
          return;
        }
        // Opened in a new tab or window: this page stays as it is.
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        if (intent !== null) rememberReviewIntent(intent);
        setMoving(provider);
      }}
      className={cx(
        "inline-flex min-h-11 w-full items-center justify-center gap-2.5 rounded-tile px-3 text-[14px] leading-5 " +
          "font-medium aria-disabled:cursor-not-allowed aria-disabled:opacity-60",
        look,
      )}
    >
      {icon}
      {moving === provider ? "이동하는 중…" : label}
    </a>
  );

  return (
    <div className="flex flex-col gap-3 border-t border-line pt-4">
      <p className="text-center text-small text-fg-secondary">다른 방법으로 계속하기</p>
      {button(
        "kakao",
        "bg-[#FEE500] text-[rgb(0_0_0/0.85)]",
        // The symbol of Kakao's official button file at its size there; black as the guide asks.
        <svg aria-hidden width="18" height="18" viewBox="24.5 14 18 18">
          <path
            fill="#000000"
            d="m33.501 16.5225c-3.5788 0-6.4785 2.4812-6.4785 5.5416 0 1.9671 1.1994 3.6955 3.0067 4.6782l-.6111 2.469c-.0227.0737-.0049.1527.0438.2071.0356.0386.0842.0596.1312.0596.0406 0 .0811-.014.1151-.0439l2.6258-1.9197c.3777.0579.7667.0895 1.1654.0895 3.5773 0 6.4786-2.4813 6.4786-5.5416s-2.8997-5.5398-6.477-5.5398z"
          />
        </svg>,
        "카카오 로그인",
      )}
      {button(
        "google",
        cx("border border-[#747775] bg-white text-[#1F1F1F]", googleSans.className),
        // Cut unchanged from Google's official button file (signin-assets.zip, light, @4x).
        <Image src="/brand/google-g.png" alt="" width={20} height={20} unoptimized />,
        "Google로 계속하기",
      )}
      <p className="text-center text-small text-fg-secondary">
        <LegalLink
          document="privacy"
          label="개인정보처리방침"
          className="inline-flex min-h-11 items-center underline underline-offset-2 hover:text-action lg:min-h-6"
        />
      </p>
    </div>
  );
}
