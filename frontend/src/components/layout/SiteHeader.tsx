import Link from "next/link";
import { Suspense } from "react";
import { Logo } from "@/components/common/Logo";
import { Top5Strip, Top5StripFallback } from "@/features/top5/Top5Strip";
import { HeaderAuth } from "./HeaderAuth";
import { HeaderHeight } from "./HeaderHeight";
import { MainNav, MainNavFallback } from "./MainNav";
import { MobileMenu } from "./MobileMenu";
import { ThemeToggle } from "./ThemeToggle";

/**
 * Global header + TOP 5 strip, fixed together at the top while scrolling (COM-003).
 * Figma 49:57 / 128:3700 (desktop, 56 + 1 + 44 + 1 = 102px; 46px logo and 44px buttons with 5px
 * above and below) / 128:4408 (mobile, 64 + 1 + 64 + 1 = 130px).
 * Parts that read the current path
 * sit in Suspense so pages with a runtime param (`/matches/[id]`) keep a prerendered shell.
 */
export function SiteHeader() {
  return (
    <header className="sticky top-0 z-30 bg-surface">
      <HeaderHeight />
      <a
        href="#main"
        className="sr-only z-50 rounded-control bg-surface px-4 py-2 focus:not-sr-only focus:absolute focus:left-4 focus:top-2"
      >
        본문으로 건너뛰기
      </a>
      <div className="border-b border-line">
        <div className="kt-container flex items-center py-2.5 lg:py-[5px]">
          <Link href="/" aria-label="KickTab 홈" className="shrink-0 rounded-control lg:mr-4">
            <span className="hidden lg:flex">
              <Logo size="header" />
            </span>
            <span className="flex lg:hidden">
              <Logo size="header-mobile" />
            </span>
          </Link>
          <div className="hidden lg:block">
            <Suspense fallback={<MainNavFallback />}>
              <MainNav />
            </Suspense>
          </div>
          <div className="flex-1" />
          {/* Account menu with 12px gaps (Figma 49:57): theme button, then the auth buttons. */}
          <div className="hidden items-center gap-3 lg:flex">
            <ThemeToggle />
            {/* Reads the path (logout on a member-only page goes to the main page). */}
            <Suspense fallback={<span className="block h-11 w-[204px]" />}>
              <HeaderAuth layout="desktop" />
            </Suspense>
          </div>
          {/* Mobile (Figma 49:572, 2026-12-14): theme button left of the menu button. */}
          <div className="flex items-center lg:hidden">
            <ThemeToggle />
            <Suspense fallback={<span className="block size-11" />}>
              <MobileMenu />
            </Suspense>
          </div>
        </div>
      </div>
      <Suspense fallback={<Top5StripFallback />}>
        <Top5Strip />
      </Suspense>
    </header>
  );
}
