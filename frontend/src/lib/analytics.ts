/**
 * Google Analytics 4 (10 deploy, user decision 2026-12-02: free, and the same Google stack as
 * the planned ad banners). The measurement ID is public and baked in at build time; without it
 * (local development) nothing is loaded and `trackEvent` does nothing.
 *
 * Page views need no code: GA4 enhanced measurement counts client-side route changes from the
 * browser history. Custom events here cover what page views cannot tell (which menu was used).
 */
export const GA_MEASUREMENT_ID = process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID ?? "";

declare global {
  interface Window {
    gtag?: (command: "event", name: string, params?: Record<string, string>) => void;
  }
}

export function trackEvent(name: string, params: Record<string, string>): void {
  if (typeof window === "undefined") return;
  window.gtag?.("event", name, params);
}

/** A main-menu press: which item and from which menu (desktop bar or mobile sheet). */
export function trackMenuClick(label: string, menu: "header" | "mobile"): void {
  trackEvent("menu_click", { menu_label: label, menu_location: menu });
}
