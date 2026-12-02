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

function browser({ id = "G-TEST", gpc = undefined, href = "https://kicktab.app/", referrer = "" } = {}) {
  const scripts = [];
  const window = {};
  const location = { href, origin: new URL(href).origin };
  const document = {
    referrer,
    title: "KickTab",
    createElement: () => ({}),
    head: { appendChild: (script) => scripts.push(script) },
  };
  const loaded = { exports: {} };
  const context = { window, location, document, navigator: { globalPrivacyControl: gpc }, URL, Date, process: { env: { NEXT_PUBLIC_GA_MEASUREMENT_ID: id } } };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, context)(() => ({}), loaded, loaded.exports);
  const sent = () => (window.dataLayer ?? []).map((args) => JSON.parse(JSON.stringify(Array.from(args))));
  return { analytics: loaded.exports, window, location, document, scripts, sent };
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
