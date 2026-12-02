/* 10 deploy: GA4 page views and menu events. Run the real module in a fake browser; no vendor
 * requests (the gtag.js script element is only recorded, never loaded). */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

const code = ts.transpileModule(fs.readFileSync(new URL("../src/lib/analytics.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const componentCode = ts.transpileModule(fs.readFileSync(new URL("../src/components/common/Analytics.tsx", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;

function browser({ id = "G-TEST", gpc = undefined, href = "https://kicktab.app/", referrer = "", stored = {}, storage = true } = {}) {
  const scripts = [];
  const listeners = [];
  const items = { ...stored };
  const localStorage = {
    getItem: (key) => { if (!storage) throw new Error("blocked"); return key in items ? items[key] : null; },
    setItem: (key, value) => { if (!storage) throw new Error("blocked"); items[key] = String(value); },
    removeItem: (key) => { if (!storage) throw new Error("blocked"); delete items[key]; },
  };
  // Network calls are only recorded: what the page lets through to the real transport.
  const requests = [];
  const window = {
    localStorage,
    addEventListener: (type, fn) => listeners.push([type, fn]),
    fetch: (input) => { requests.push(`fetch ${input}`); return Promise.resolve("sent"); },
  };
  const navigator = { globalPrivacyControl: gpc, sendBeacon: (url) => { requests.push(`beacon ${url}`); return true; } };
  const location = { href, origin: new URL(href).origin, hostname: new URL(href).hostname };
  const cookieWrites = [];
  let cookies = "_ga=GA1.1.1; kt_access=x; _ga_TEST=GS1.1";
  const document = {
    referrer,
    title: "KickTab",
    createElement: () => ({}),
    head: { appendChild: (script) => scripts.push(script) },
    get cookie() { return cookies; },
    set cookie(value) { cookieWrites.push(value); },
  };
  const loaded = { exports: {} };
  const context = { window, location, document, navigator, URL, Response, Date, process: { env: { NEXT_PUBLIC_GA_MEASUREMENT_ID: id } } };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, context)(() => ({}), loaded, loaded.exports);
  const sent = () => (window.dataLayer ?? []).map((args) => JSON.parse(JSON.stringify(Array.from(args))));
  return { analytics: loaded.exports, window, location, document, scripts, sent, items, listeners, cookieWrites, requests, navigator };
}

// Run the actual route effect with controlled title delivery and timers; no tag is loaded.
function pageViews(b) {
  let now = 0, serial = 0, pathname = null, effect, cleanup;
  const previous = { current: null };
  const timers = new Map();
  const observers = new Set();
  b.window.setTimeout = (fn, delay) => {
    const id = ++serial;
    timers.set(id, { fn, at: now + delay });
    return id;
  };
  b.window.clearTimeout = (id) => timers.delete(id);
  class MutationObserver {
    constructor(fn) { this.fn = fn; }
    observe() { observers.add(this); }
    disconnect() { observers.delete(this); }
  }
  const loaded = { exports: {} };
  const require = (name) => name === "react"
    ? { useRef: () => previous, useEffect: (fn) => { effect = fn; } }
    : name === "next/navigation" ? { usePathname: () => pathname } : b.analytics;
  vm.runInNewContext(`(function(require,module,exports){${componentCode}\n})`, {
    window: b.window, document: b.document, MutationObserver,
  })(require, loaded, loaded.exports);
  const navigate = (href, title) => {
    b.location.href = new URL(href, b.location.origin).href;
    const next = new URL(b.location.href).pathname;
    b.document.title = title;
    if (next === pathname) return;
    cleanup?.();
    pathname = next;
    loaded.exports.Analytics();
    cleanup = effect();
  };
  navigate(b.location.href, b.document.title);
  return {
    navigate,
    title(value) {
      b.document.title = value;
      for (const observer of [...observers]) observer.fn();
    },
    advance(ms) {
      const end = now + ms;
      for (;;) {
        const first = [...timers].sort((a, c) => a[1].at - c[1].at || a[0] - c[0])[0];
        if (!first || first[1].at > end) break;
        now = first[1].at;
        timers.delete(first[0]);
        first[1].fn();
      }
      now = end;
    },
  };
}

test("cleanUrl keeps origin and path only", () => {
  const { analytics } = browser();
  assert.equal(analytics.cleanUrl("https://kicktab.app/login?returnTo=%2Fmypage&token=x#top"), "https://kicktab.app/login");
  assert.equal(analytics.cleanUrl("https://search.example/s?q=kicktab"), "https://search.example/s");
  assert.equal(analytics.cleanUrl(""), "");
  assert.equal(analytics.cleanUrl("android-app://com.example"), "");
});

test("page views and events carry no query string, and the tag loads once", () => {
  const b = browser({ href: "https://kicktab.app/login?returnTo=%2Fmypage&token=secret", referrer: "https://search.example/s?q=me" });
  b.analytics.trackPageView(null);
  b.location.href = "https://kicktab.app/standings?league=39";
  b.document.title = "리그 순위 | KickTab";
  b.analytics.trackPageView("/login");
  b.analytics.trackMenuClick("리그 순위", "mobile");

  assert.equal(b.scripts.length, 1);
  assert.equal(b.scripts[0].src, "https://www.googletagmanager.com/gtag/js?id=G-TEST");
  const sent = b.sent();
  // The tag is configured only with cleaned pages, and the last config (which later events such
  // as the menu click inherit) is the page the visitor is on now (Codex 10 N8).
  const configs = sent.filter((c) => c[0] === "config").map((c) => c[2]);
  assert.deepEqual(JSON.parse(JSON.stringify(configs)), [
    { send_page_view: false, page_location: "https://kicktab.app/login", page_referrer: "https://search.example/s", page_title: "KickTab" },
    { send_page_view: false, page_location: "https://kicktab.app/standings", page_referrer: "https://kicktab.app/login", page_title: "리그 순위 | KickTab", update: true },
  ]);
  assert.deepEqual([...sent.slice(-3).map((c) => `${c[0]}:${c[1]}`)].join(","), "config:G-TEST,event:page_view,event:menu_click");
  const views = sent.filter((c) => c[0] === "event" && c[1] === "page_view").map((c) => c[2]);
  assert.deepEqual(JSON.parse(JSON.stringify(views)), [
    { page_location: "https://kicktab.app/login", page_referrer: "https://search.example/s", page_title: "KickTab" },
    { page_location: "https://kicktab.app/standings", page_referrer: "https://kicktab.app/login", page_title: "리그 순위 | KickTab" },
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(sent.at(-1))), ["event", "menu_click", {
    page_location: "https://kicktab.app/standings", page_referrer: "https://kicktab.app/login", page_title: "리그 순위 | KickTab",
    menu_label: "리그 순위", menu_location: "mobile",
  }]);
  // The tag's own automatic events (user_engagement) read the global default (Codex 10 N13).
  const sets = sent.filter((c) => c[0] === "set").map((c) => c[1]);
  assert.equal(JSON.stringify(sets), JSON.stringify(views));
  assert.ok(!JSON.stringify(sent).includes("?"), "no query string reaches Google");
});

test("an event while the next view waits for its title names the page on screen", () => {
  const b = browser({ href: "https://kicktab.app/teams" });
  // Before the first page view nothing is configured: the event is not sent.
  b.analytics.trackMenuClick("팀 탐색", "header");
  assert.equal(b.window.dataLayer, undefined);

  b.document.title = "팀 탐색 | KickTab";
  b.analytics.trackPageView(null);
  b.location.href = "https://kicktab.app/teams/50?tab=matches";
  b.document.title = "";
  b.analytics.trackMenuClick("리그 순위", "header");
  assert.deepEqual(b.sent().at(-1), ["event", "menu_click", {
    page_location: "https://kicktab.app/teams/50", page_referrer: "https://kicktab.app/teams", page_title: "",
    menu_label: "리그 순위", menu_location: "header",
  }]);
});

test("Global Privacy Control or no measurement ID: nothing is loaded or sent", () => {
  for (const options of [{ gpc: true }, { id: "" }]) {
    const b = browser(options);
    b.analytics.trackPageView(null);
    b.analytics.trackMenuClick("팀 탐색", "header");
    assert.equal(b.scripts.length, 0);
    assert.equal(b.window.dataLayer, undefined);
    assert.equal(b.window.gtag, undefined);
  }
});

test("a page view is inert during server rendering without browser globals", () => {
  const loaded = { exports: {} };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, {
    process: { env: { NEXT_PUBLIC_GA_MEASUREMENT_ID: "G-TEST" } },
  })(() => ({}), loaded, loaded.exports);
  assert.equal(loaded.exports.trackPageView(null), false);
  assert.doesNotThrow(() => loaded.exports.trackMenuClick("팀 탐색", "header"));
});

test("a refusal saved in '쿠키 설정' loads nothing", () => {
  const b = browser({ stored: { "kt-analytics-off": "1" } });
  b.analytics.trackPageView(null);
  assert.equal(b.scripts.length, 0);
  assert.equal(b.window.dataLayer, undefined);
});

test("refusing stops a running tag at once and removes its cookies; allowing counts from the next page", () => {
  const b = browser({ href: "https://www.kicktab.app/teams" });
  b.analytics.trackPageView(null);
  const before = b.sent().length;

  assert.equal(b.analytics.setAnalyticsAllowed(false), true);
  assert.equal(b.items["kt-analytics-off"], "1");
  assert.equal(b.window["ga-disable-G-TEST"], true);
  // Both GA cookies on the host and on each parent domain; the login cookie is left alone.
  assert.deepEqual(b.cookieWrites.map((c) => c.split(";")[0] + (c.match(/domain=[^;]+/)?.[0] ? ` ${c.match(/domain=[^;]+/)[0]}` : "")), [
    "_ga=", "_ga= domain=.www.kicktab.app", "_ga= domain=.kicktab.app",
    "_ga_TEST=", "_ga_TEST= domain=.www.kicktab.app", "_ga_TEST= domain=.kicktab.app",
  ]);
  assert.ok(b.cookieWrites.every((c) => c.includes("expires=Thu, 01 Jan 1970")));
  b.analytics.trackPageView("/teams");
  b.analytics.trackMenuClick("리그 순위", "header");
  assert.equal(b.sent().length, before, "nothing more is queued after the refusal");

  // Allowing again waits for the next page (Codex 10 N16): a click on the same page sends nothing.
  assert.equal(b.analytics.setAnalyticsAllowed(true), true);
  assert.equal("kt-analytics-off" in b.items, false);
  assert.equal(b.window["ga-disable-G-TEST"], true);
  b.analytics.trackMenuClick("리그 순위", "header");
  assert.equal(b.sent().length, before);
  b.location.href = "https://www.kicktab.app/results";
  b.analytics.trackPageView("/teams");
  assert.equal(b.window["ga-disable-G-TEST"], false);
  assert.equal(b.sent().at(-1)[1], "page_view");
  b.analytics.trackMenuClick("리그 순위", "header");
  assert.equal(b.sent().at(-1)[1], "menu_click");
  assert.equal(b.scripts.length, 1);
});

test("after a refusal the page drops the tag's batched collection requests (Codex 10 N15)", async () => {
  const b = browser();
  b.analytics.trackPageView(null);
  const collect = "https://region1.google-analytics.com/g/collect?v=2&en=menu_click";
  // While allowed, requests pass through to the real transport.
  assert.equal(await b.window.fetch(collect), "sent");
  b.analytics.setAnalyticsAllowed(false);
  assert.equal((await b.window.fetch(collect)).status, 204);
  assert.equal(b.navigator.sendBeacon("https://analytics.google.com/g/collect?v=2"), true);
  // Other requests are untouched.
  assert.equal(await b.window.fetch("https://kicktab.app/api/v1/teams"), "sent");
  assert.deepEqual([...b.requests], [`fetch ${collect}`, "fetch https://kicktab.app/api/v1/teams"]);
  // Still dropped after allowing again, until the next page view.
  b.analytics.setAnalyticsAllowed(true);
  assert.equal((await b.window.fetch(collect)).status, 204);
  b.location.href = "https://kicktab.app/results";
  b.analytics.trackPageView("/");
  assert.equal(await b.window.fetch(collect), "sent");
});

test("a refusal saved in another tab stops this tab's tag", () => {
  const b = browser();
  b.analytics.trackPageView(null);
  const [, onStorage] = b.listeners.find(([type]) => type === "storage");
  b.items["kt-analytics-off"] = "1";
  onStorage({ key: "kt-analytics-off" });
  assert.equal(b.window["ga-disable-G-TEST"], true);
  // Allowed again there: this tab stays paused until its next page view.
  delete b.items["kt-analytics-off"];
  onStorage({ key: "kt-analytics-off" });
  assert.equal(b.window["ga-disable-G-TEST"], true);
  b.location.href = "https://kicktab.app/results";
  b.analytics.trackPageView("/");
  assert.equal(b.window["ga-disable-G-TEST"], false);
});

test("a browser that cannot store the choice changes nothing", () => {
  const b = browser({ storage: false });
  assert.equal(b.analytics.analyticsRefused(), false);
  assert.equal(b.analytics.setAnalyticsAllowed(false), false);
  assert.equal(b.window["ga-disable-G-TEST"], undefined);
  assert.equal(b.cookieWrites.length, 0);
});

test("N17: a title wait started before refusing and allowing cannot resume the current page", () => {
  const b = browser({ href: "https://kicktab.app/teams" });
  const page = pageViews(b);
  page.advance(0);
  page.navigate("/teams/50", "");
  page.advance(0);
  b.analytics.setAnalyticsAllowed(false);
  b.analytics.setAnalyticsAllowed(true);
  const before = b.sent().length;
  page.title("팀 상세 | KickTab");
  page.advance(3000);
  b.analytics.trackMenuClick("지난 경기", "header");
  assert.equal(b.sent().length, before);
  assert.equal(b.window["ga-disable-G-TEST"], true);

  page.navigate("/results", "지난 경기 | KickTab");
  page.advance(0);
  const last = b.sent().at(-1);
  assert.equal(last[1], "page_view");
  assert.equal(last[2].page_location, "https://kicktab.app/results");
  assert.equal(last[2].page_referrer, "https://kicktab.app/teams");
  assert.equal(b.window["ga-disable-G-TEST"], false);
});

test("N17: another tab's choice invalidates a pending first view even before the tag is started", () => {
  const b = browser({ href: "https://kicktab.app/teams/50" });
  b.document.title = "";
  const page = pageViews(b);
  page.advance(0);
  b.items["kt-analytics-off"] = "1";
  for (const [type, fn] of b.listeners) if (type === "storage") fn({ key: "kt-analytics-off", newValue: "1" });
  delete b.items["kt-analytics-off"];
  for (const [type, fn] of b.listeners) if (type === "storage") fn({ key: "kt-analytics-off", newValue: null });
  page.title("팀 상세 | KickTab");
  assert.equal(b.window.dataLayer, undefined);
  page.navigate("/teams", "팀 탐색 | KickTab");
  page.advance(0);
  assert.equal(b.sent().at(-1)[2].page_location, "https://kicktab.app/teams");
});

test("N17: the old three-second fallback also cannot resume after allowing", () => {
  const b = browser({ href: "https://kicktab.app/teams" });
  const page = pageViews(b);
  page.advance(0);
  page.navigate("/teams/50", "");
  page.advance(0);
  b.analytics.setAnalyticsAllowed(false);
  b.analytics.setAnalyticsAllowed(true);
  const before = b.sent().length;
  page.advance(3000);
  assert.equal(b.sent().length, before);
  assert.equal(b.window["ga-disable-G-TEST"], true);
});

test("a new route opened after allowing can wait for its title and then resume once", () => {
  const b = browser({ href: "https://kicktab.app/teams" });
  const page = pageViews(b);
  page.advance(0);
  b.analytics.setAnalyticsAllowed(false);
  b.analytics.setAnalyticsAllowed(true);
  page.navigate("/results", "");
  page.advance(100);
  assert.equal(b.window["ga-disable-G-TEST"], true);
  page.title("지난 경기 | KickTab");
  page.advance(3000);
  assert.equal(b.sent().filter((x) => x[0] === "event" && x[1] === "page_view").length, 2);
  assert.equal(b.window["ga-disable-G-TEST"], false);
});

test("saving an unchanged allowed choice does not discard a pending page view", () => {
  const b = browser();
  b.document.title = "";
  const page = pageViews(b);
  page.advance(0);
  b.analytics.setAnalyticsAllowed(true);
  page.title("KickTab");
  assert.equal(b.sent().at(-1)[1], "page_view");
});

test("allowing before the route effect starts still waits for a different navigation", () => {
  const b = browser();
  b.analytics.setAnalyticsAllowed(false);
  b.analytics.setAnalyticsAllowed(true);
  const page = pageViews(b);
  page.advance(0);
  assert.equal(b.window.dataLayer, undefined);
  page.navigate("/results", "지난 경기 | KickTab");
  page.advance(0);
  assert.equal(b.sent().at(-1)[2].page_location, "https://kicktab.app/results");
});

test("allowing a saved refusal before the first route effect still waits for the next page", () => {
  const b = browser({ stored: { "kt-analytics-off": "1" } });
  b.analytics.setAnalyticsAllowed(true);
  const page = pageViews(b);
  page.advance(0);
  assert.equal(b.window.dataLayer, undefined);
  page.navigate("/results", "지난 경기 | KickTab");
  page.advance(0);
  assert.equal(b.sent().at(-1)[2].page_location, "https://kicktab.app/results");
});

test("returning to the same path through another route after allowing can resume", () => {
  const b = browser({ href: "https://kicktab.app/teams" });
  const page = pageViews(b);
  page.advance(0);
  b.analytics.setAnalyticsAllowed(false);
  b.analytics.setAnalyticsAllowed(true);
  page.navigate("/results", "");
  page.advance(0);
  page.navigate("/teams", "팀 탐색 | KickTab");
  page.advance(3000);
  const views = b.sent().filter((x) => x[0] === "event" && x[1] === "page_view");
  assert.equal(views.length, 2);
  assert.equal(views.at(-1)[2].page_location, "https://kicktab.app/teams");
  assert.equal(b.window["ga-disable-G-TEST"], false);
});
