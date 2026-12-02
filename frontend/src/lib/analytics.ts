/**
 * Google Analytics 4 (10 deploy, user decision 2026-12-02: free, and the same Google stack as
 * the planned ad banners). The measurement ID is public and baked in at build time; without it
 * (local development) nothing is loaded and nothing is sent.
 *
 * Only paths reach Google (Codex 10 N2): every page view and event carries a page address and
 * referrer without query string or hash, so filters, return paths or any one-time value in a
 * URL never leave the site. Page views are sent here on each route change; the GA stream's
 * history-based page views must stay off so they are not counted twice with full URLs.
 *
 * Refusal (Codex 10 N3): a browser that sends Global Privacy Control loads nothing at all, and
 * Google's opt-out add-on blocks the tag itself (privacy policy, article 9).
 */
export const GA_MEASUREMENT_ID = process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID ?? "";

type Gtag = (...args: unknown[]) => void;

declare global {
  interface Window {
    dataLayer?: unknown[];
    gtag?: Gtag;
  }
  interface Navigator {
    globalPrivacyControl?: boolean;
  }
}

/** Origin and path only; an empty string for anything that is not an http(s) URL. */
export function cleanUrl(href: string): string {
  try {
    const url = new URL(href);
    return url.protocol === "http:" || url.protocol === "https:" ? `${url.origin}${url.pathname}` : "";
  } catch {
    return "";
  }
}

export function analyticsEnabled(): boolean {
  return GA_MEASUREMENT_ID !== "" && typeof window !== "undefined" && navigator.globalPrivacyControl !== true;
}

let started = false;
let configured = false;
let currentPage: { page_location: string; page_referrer: string; page_title: string } | null = null;

/**
 * Define gtag once and load gtag.js; commands wait in dataLayer until it arrives. The tag is
 * configured by the first page view, so it never sees an uncleaned address.
 */
function start(): void {
  if (started) return;
  started = true;
  window.dataLayer = window.dataLayer ?? [];
  const gtag: Gtag = function () {
    // gtag.js reads the arguments object itself, as in Google's snippet.
    // eslint-disable-next-line prefer-rest-params
    window.dataLayer!.push(arguments);
  };
  window.gtag = gtag;
  gtag("js", new Date());
  const script = document.createElement("script");
  script.async = true;
  script.src = `https://www.googletagmanager.com/gtag/js?id=${encodeURIComponent(GA_MEASUREMENT_ID)}`;
  document.head.appendChild(script);
}

/** One page view for the current path; `previous` is the path the visitor came from in the app. */
export function trackPageView(previous: string | null): void {
  if (!analyticsEnabled()) return;
  start();
  const page = {
    page_location: cleanUrl(location.href),
    page_referrer: previous === null ? cleanUrl(document.referrer) : cleanUrl(new URL(previous, location.origin).href),
    page_title: document.title,
  };
  // The page goes in twice. `set` is the global default the tag's own automatic events read
  // (user_engagement would otherwise carry the full address with its query, Codex 10 N13).
  // Config-level page values win over `set` (Codex 10 N8), so the config carries it as well.
  // After the first page the config is updated in place (`update: true`, Google's single-page-app
  // form), not configured anew.
  window.gtag!("set", page);
  window.gtag!("config", GA_MEASUREMENT_ID, { send_page_view: false, ...page, ...(configured ? { update: true } : {}) });
  configured = true;
  currentPage = page;
  window.gtag!("event", "page_view", { ...page });
}

/**
 * Events also name their page themselves: the Google tag's own settings can win over the
 * on-page config (seen on the server, 2026-12-02), and then an event without page values would
 * fall back to the full address with its query.
 *
 * The page is the one on screen when the event happens (Codex 10 N14). While a new page's view
 * still waits for its title, the event takes the new path and the title it has so far, with
 * the last counted page as its referrer. Before the first page view nothing is configured yet,
 * so such an event is not sent.
 */
export function trackEvent(name: string, params: Record<string, string>): void {
  if (!analyticsEnabled() || !started || !currentPage) return;
  const here = cleanUrl(location.href);
  const page = here === currentPage.page_location
    ? currentPage
    : { page_location: here, page_referrer: currentPage.page_location, page_title: document.title };
  window.gtag?.("event", name, { ...page, ...params });
}

/** A main-menu press: which item and from which menu (desktop bar or mobile sheet). */
export function trackMenuClick(label: string, menu: "header" | "mobile"): void {
  trackEvent("menu_click", { menu_label: label, menu_location: menu });
}
