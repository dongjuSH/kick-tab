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
 * Google's opt-out add-on blocks the tag itself (privacy policy, article 9). The footer's
 * '쿠키 설정' turns statistics off for this browser on every device (user decision 2026-12-02:
 * collected by default, refusable at any time, ahead of the ad banners).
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

/** This browser's refusal from '쿠키 설정' (privacy policy, article 9). */
const OPT_OUT_KEY = "kt-analytics-off";

/** The browser asks not to be tracked (GPC): statistics stay off and the setting cannot turn them on. */
export function privacySignal(): boolean {
  return typeof navigator !== "undefined" && navigator.globalPrivacyControl === true;
}

/** Whether the visitor refused statistics in '쿠키 설정'. Storage that cannot be read counts as not refused. */
export function analyticsRefused(): boolean {
  try {
    return window.localStorage.getItem(OPT_OUT_KEY) === "1";
  } catch {
    return false;
  }
}

export function analyticsEnabled(): boolean {
  return GA_MEASUREMENT_ID !== "" && typeof window !== "undefined" && !privacySignal() && !analyticsRefused();
}

/**
 * Paused after a refusal until the next page view (Codex 10 N16): allowing again in this tab or
 * another one resumes only when the visitor opens the next page, as '쿠키 설정' says.
 */
let paused = false;
let privacyVersion = 0;
let resumeAfterPage: string | null = null;
let listeningForPrivacy = false;

/** Google's documented switch: while true, a loaded tag handles no new command. */
function pauseTag(pause: boolean): void {
  paused = pause;
  resumeAfterPage = pause ? cleanUrl(location.href) : null;
  (window as unknown as Record<string, unknown>)[`ga-disable-${GA_MEASUREMENT_ID}`] = pause;
}

/** Capture a navigation before its title wait (N17), including before the tag's first load. */
export function beginPageView() {
  if (typeof window === "undefined") return { privacyVersion, page: "" };
  if (!listeningForPrivacy) {
    listeningForPrivacy = true;
    window.addEventListener("storage", (event) => {
      if (event.key !== OPT_OUT_KEY && event.key !== null) return;
      privacyVersion += 1;
      if (GA_MEASUREMENT_ID !== "") pauseTag(true);
    });
  }
  const page = cleanUrl(location.href);
  // A later navigation qualifies, even if its own title arrives late or it returns to this path.
  if (paused && analyticsEnabled() && page !== resumeAfterPage) resumeAfterPage = null;
  return { privacyVersion, page };
}

/** A GA collection request (any region of google-analytics.com, or analytics.google.com). */
function isCollect(target: unknown): boolean {
  try {
    const href = typeof Request !== "undefined" && target instanceof Request ? target.url : String(target);
    const { hostname } = new URL(href, location.href);
    return /(^|\.)google-analytics\.com$/.test(hostname) || /(^|\.)analytics\.google\.com$/.test(hostname);
  } catch {
    return false;
  }
}

/**
 * ga-disable stops new commands, but the tag still sends what it had already batched (seen
 * about 300ms after a refusal, Codex 10 N15). So the page itself drops every collection request
 * while statistics are refused or paused: nothing at all leaves after a refusal.
 */
function guardTransport(): void {
  const blocked = (target: unknown) => (paused || analyticsRefused()) && isCollect(target);
  if (typeof window.fetch === "function") {
    const send = window.fetch;
    window.fetch = function (this: unknown, input: RequestInfo | URL, init?: RequestInit) {
      return blocked(input) ? Promise.resolve(new Response(null, { status: 204 })) : send.call(this, input, init);
    } as typeof window.fetch;
  }
  if (typeof navigator.sendBeacon === "function") {
    const beacon = navigator.sendBeacon.bind(navigator);
    navigator.sendBeacon = (url, data) => (blocked(url) ? true : beacon(url, data));
  }
}

/** Expire the GA cookies (`_ga`, `_ga_<ID>`) on this host and every parent domain the tag may have used. */
function clearAnalyticsCookies(): void {
  const names = document.cookie
    .split(";")
    .map((part) => part.split("=")[0].trim())
    .filter((name) => name === "_ga" || name.startsWith("_ga_"));
  const labels = location.hostname.split(".");
  const domains = [""];
  for (let i = 0; i < labels.length - 1; i += 1) domains.push(`; domain=.${labels.slice(i).join(".")}`);
  for (const name of names) {
    for (const domain of domains) document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/${domain}`;
  }
}

/**
 * Save the visitor's choice. Refusing stops a tag that is already running at once (new commands
 * and anything it had batched) and removes its cookies. Allowing again counts from the next page
 * the visitor opens: the tag stays paused until then (the page on screen may already have been
 * counted before the refusal). Returns false when the browser cannot store the choice, and then
 * nothing changes.
 */
export function setAnalyticsAllowed(allowed: boolean): boolean {
  let changed = false;
  try {
    const wasRefused = window.localStorage.getItem(OPT_OUT_KEY) === "1";
    if (allowed) window.localStorage.removeItem(OPT_OUT_KEY);
    else window.localStorage.setItem(OPT_OUT_KEY, "1");
    changed = wasRefused === allowed;
  } catch {
    return false;
  }
  if (changed) privacyVersion += 1;
  if (GA_MEASUREMENT_ID !== "") {
    if (changed || !allowed) pauseTag(true);
    if (!allowed) clearAnalyticsCookies();
  }
  return true;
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
  guardTransport();
  gtag("js", new Date());
  const script = document.createElement("script");
  script.async = true;
  script.src = `https://www.googletagmanager.com/gtag/js?id=${encodeURIComponent(GA_MEASUREMENT_ID)}`;
  document.head.appendChild(script);
}

/** Count a current view only if its navigation still has the same privacy choice. */
export function trackPageView(previous: string | null, view = beginPageView()): boolean {
  if (!analyticsEnabled() || view.privacyVersion !== privacyVersion || view.page !== cleanUrl(location.href)) return false;
  if (paused && resumeAfterPage !== null) return false;
  start();
  if (paused) pauseTag(false);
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
  return true;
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
  if (!analyticsEnabled() || !started || !currentPage || paused) return;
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
