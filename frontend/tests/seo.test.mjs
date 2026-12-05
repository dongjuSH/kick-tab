/* SEO C rules (guide §10.6): canonical and indexing per address, page metadata, the sitemap
 * addresses and XML, and the kept sitemap (fresh, stale, partial, failed, concurrent). Real TS
 * modules, no network. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";

const loadDependency = createRequire(import.meta.url);
/** Values made inside the module sandbox compared as plain JSON (their prototypes differ). */
const same = (actual, expected, message) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected, message);
const root = fileURLToPath(new URL("../src", import.meta.url));
function loader(mocks = {}, globals = {}) {
  const cache = new Map();
  function load(request, from = root) {
    if (Object.hasOwn(mocks, request)) return mocks[request];
    if (!request.startsWith(".") && !request.startsWith("@/")) return loadDependency(request);
    let file = request.startsWith("@/") ? path.join(root, request.slice(2)) : path.resolve(from, request);
    file = [file, `${file}.ts`, `${file}.tsx`].find((candidate) => fs.existsSync(candidate) && fs.statSync(candidate).isFile());
    assert.ok(file, `module ${request}`);
    if (cache.has(file)) return cache.get(file).exports;
    const loaded = { exports: {} };
    cache.set(file, loaded);
    const code = ts.transpileModule(fs.readFileSync(file, "utf8"), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 },
    }).outputText;
    const execute = vm.runInNewContext(`(function(require,module,exports){${code}\n})`, {
      console, Date, URLSearchParams, URL, AbortSignal, Response, Error, process, ...globals,
    }, { filename: file });
    execute((name) => load(name, path.dirname(file)), loaded, loaded.exports);
    return loaded.exports;
  }
  return load;
}

const load = loader();
const indexing = load("@/lib/seo/indexing");
const { parseStandingsUrl } = load("@/features/standings/model");
const query = (qs) => {
  const params = new URLSearchParams(qs);
  return (key) => params.get(key);
};
const standings = (qs, current = 2026) => indexing.standingsIndexing(parseStandingsUrl(query(qs)), current);
const NO = { canonical: null, index: false };

test("main page: the plain address only; a date, team or competition view is not indexed", () => {
  same(indexing.homeIndexing(query("")), { canonical: "/", index: true });
  same(indexing.homeIndexing(query("utm_source=x")), { canonical: "/", index: true });
  same(indexing.homeIndexing(query("date=")), { canonical: "/", index: true });
  for (const qs of ["date=2026-12-05", "team=40", "competitions=39", "from=all"]) same(indexing.homeIndexing(query(qs)), NO, qs);
});

test("standings: league and season always named, default stage and type dropped, order fixed", () => {
  same(standings(""), { canonical: "/standings?league=39&season=2026", index: true });
  same(standings("league="), { canonical: "/standings?league=39&season=2026", index: true });
  same(standings("type=goals&season=2025&league=140&utm=1"), { canonical: "/standings?league=140&season=2025", index: true });
  same(standings("league=39&type=assists"), { canonical: "/standings?league=39&season=2026&type=assists", index: true });
  same(standings("league=2&season=2025&stage=r16&type=saves"), { canonical: "/standings?league=2&season=2025&stage=r16&type=saves", index: true });
  same(standings("league=2&stage=league"), { canonical: "/standings?league=2&season=2026", index: true });
  // A league table has no stages: ignored like on screen, even an unknown one.
  same(standings("league=39&stage=r16"), { canonical: "/standings?league=39&season=2026", index: true });
  same(standings("league=39&stage=zzz"), { canonical: "/standings?league=39&season=2026", index: true });
});

test("standings: invalid stage or type is not indexed; an unknown current season states no canonical", () => {
  same(standings("league=2&stage=zzz"), NO);
  same(standings("league=39&type=fouls"), NO);
  same(standings("league=45"), NO);
  same(standings("season=abc"), NO);
  same(standings("league=39", null), { canonical: null, index: true });
  same(standings("league=39&season=2025", null), { canonical: "/standings?league=39&season=2025", index: true });
});

test("team and match pages: their own address without inner tabs", () => {
  same(indexing.teamIndexing(40), { canonical: "/teams/40", index: true });
  same(indexing.matchIndexing(1234), { canonical: "/matches/1234", index: true });
});

test("teams list: league and page ≥ 2 kept; a search, a picked team or an invalid condition is not indexed", () => {
  const teams = (qs) => indexing.teamsIndexing(query(qs));
  same(teams(""), { canonical: "/teams", index: true });
  same(teams("league=39"), { canonical: "/teams?league=39", index: true });
  same(teams("page=2&league=140"), { canonical: "/teams?league=140&page=2", index: true });
  same(teams("league=39&page=1"), { canonical: "/teams?league=39", index: true });
  // An empty or blank search is no search on screen either.
  same(teams("q="), { canonical: "/teams", index: true });
  same(teams("q=%20%20"), { canonical: "/teams", index: true });
  for (const qs of ["q=맨시", "team=50", "league=45", "league=abc", "page=0", "page=x", "team=99999999999", `q=${"a".repeat(41)}`]) {
    same(teams(qs), NO, qs);
  }
});

test("results: a season with at most one competition and its pages", () => {
  const results = (qs, offered = OFFERED) => indexing.resultsIndexing(query(qs), offered);
  same(results(""), { canonical: "/results?season=2026", index: true });
  same(results("season=2025&page=3"), { canonical: "/results?season=2025&page=3", index: true });
  same(results("competitions=39&season=2025"), { canonical: "/results?season=2025&competitions=39", index: true });
  same(results("", { ...OFFERED, current: null, seasons: null }), { canonical: null, index: true });
  for (const qs of ["team=40", "competitions=39,140", "competitions=x", "season=abc", "page=-1"]) same(results(qs), NO, qs);
  // The API's last page is 10000 (later pages are 422, Codex N4).
  same(results("page=10000"), { canonical: "/results?season=2026&page=10000", index: true });
  same(results("page=10001"), NO);
});

const OFFERED = {
  current: 2026,
  seasons: [2026, 2025],
  competitions: [
    { id: 39, seasons: [{ season: 2026, availability: "available" }, { season: 2025, availability: "available" }] },
    { id: 528, seasons: [{ season: 2026, availability: "no_data" }, { season: 2025, availability: "available" }] },
  ],
};

test("results: a season or competition the service does not offer is not indexed (Codex N1)", () => {
  const results = (qs, offered = OFFERED) => indexing.resultsIndexing(query(qs), offered);
  // The API answers 404 (season) / 422 (competition) and the screen says it is not offered.
  for (const qs of ["season=1990", "season=2024", "season=2026&competitions=99999", "competitions=99999"]) same(results(qs), NO, qs);
  // An offered competition without data that season is an empty list.
  same(results("season=2026&competitions=528"), NO);
  same(results("season=2025&competitions=528"), { canonical: "/results?season=2025&competitions=528", index: true });
  // Not readable now: the address alone decides (no new noindex for a failed read).
  const unknown = { current: null, seasons: null, competitions: null };
  same(results("season=1990", unknown), { canonical: "/results?season=1990", index: true });
  same(results("season=2026&competitions=99999", unknown), { canonical: "/results?season=2026&competitions=99999", index: true });
  same(results("season=1990", { ...OFFERED, competitions: null }), NO, "seasons known");
});

test("image credits: the list and its pages; a search or a player is not indexed", () => {
  const credits = (qs) => indexing.imageCreditsIndexing(query(qs));
  same(credits(""), { canonical: "/image-credits", index: true });
  same(credits("page=2"), { canonical: "/image-credits?page=2", index: true });
  for (const qs of ["q=홀란", "player=1100", "page=abc"]) same(credits(qs), NO, qs);
});

test("page metadata: one final title for the page, Open Graph and Twitter; noindex and canonical only as told", () => {
  const { pageMetadata, NOINDEX } = load("@/lib/seo/metadata");
  const meta = pageMetadata({ title: "아스널 경기 일정·결과·선수단", description: "설명", indexing: { canonical: "/teams/42", index: true } });
  assert.equal(meta.title.absolute, "아스널 경기 일정·결과·선수단 | 킥탭");
  assert.equal(meta.openGraph.title, meta.title.absolute);
  assert.equal(meta.twitter.title, meta.title.absolute);
  assert.equal(meta.openGraph.description, "설명");
  assert.equal(meta.openGraph.url, "/teams/42");
  same(meta.alternates, { canonical: "/teams/42" });
  assert.equal(meta.robots, undefined);
  const hidden = pageMetadata({ title: "로그인", indexing: NOINDEX });
  assert.equal(hidden.alternates, undefined);
  same(hidden.robots, { index: false, follow: true });
  const home = pageMetadata({ title: "KickTab(킥탭) — 해외 축구 일정·결과·순위", absolute: true, indexing: { canonical: "/", index: true } });
  assert.equal(home.title.absolute, "KickTab(킥탭) — 해외 축구 일정·결과·순위");
});

const DATA = {
  seasons: [{ season: 2026, label: "2026-27", current: true }, { season: 2025, label: "2025-26", current: false }],
  teams: [40, 50],
  tables: [
    { league: 39, season: 2026, types: ["goals", "assists"], stages: [] },
    { league: 2, season: 2025, types: ["assists"], stages: ["r16", "final"] },
  ],
};

test("sitemap addresses are the pages' own canonical addresses", () => {
  const { sitemapPaths } = load("@/lib/seo/sitemap");
  same(sitemapPaths(DATA), [
    "/", "/teams", "/terms", "/privacy", "/privacy/consent",
    "/standings?league=39&season=2026", "/standings?league=39&season=2026&type=assists",
    "/standings?league=2&season=2025", "/standings?league=2&season=2025&type=assists",
    "/standings?league=2&season=2025&stage=r16", "/standings?league=2&season=2025&stage=final",
    "/teams/40", "/teams/50",
  ]);
});

test("sitemap XML escapes & once and parses back to the same addresses", () => {
  const { sitemapXml } = load("@/lib/seo/sitemap");
  const xml = sitemapXml(["/", "/standings?league=39&season=2026&type=assists"]);
  assert.match(xml, /^<\?xml version="1.0" encoding="UTF-8"\?>\n<urlset xmlns="http:\/\/www.sitemaps.org\/schemas\/sitemap\/0.9">/);
  assert.equal(/&(?!amp;)/.test(xml), false);
  assert.equal(xml.includes("&amp;amp;"), false);
  assert.equal(xml.includes("lastmod"), false);
  const locs = [...xml.matchAll(/<loc>([^<]*)<\/loc>/g)].map((m) => m[1].replace(/&amp;/g, "&"));
  same(locs, ["https://kicktab.app/", "https://kicktab.app/standings?league=39&season=2026&type=assists"]);
});

function clockedCache(answers) {
  let time = 0;
  let calls = 0;
  const read = async () => {
    calls += 1;
    const next = answers.shift();
    await new Promise((resolve) => setTimeout(resolve, 5));
    if (next instanceof Error) throw next;
    return next;
  };
  const { sitemapCache, SITEMAP_FRESH_MS, SITEMAP_PARTIAL_MS } = load("@/lib/seo/sitemap");
  const get = sitemapCache(read, () => time);
  return {
    get: async () => (await get())?.xml ?? null,
    copy: get,
    advance: (ms) => (time += ms),
    calls: () => calls,
    FRESH: SITEMAP_FRESH_MS,
    PARTIAL: SITEMAP_PARTIAL_MS,
  };
}
const ok = (teams = [40]) => ({ data: { ...DATA, teams }, meta: { partial: [] } });
const partial = (teams = [40]) => ({ data: { ...DATA, teams }, meta: { partial: ["teams"] } });

test("kept sitemap: nothing kept and the read fails → null (503), never an empty list", async () => {
  const cache = clockedCache([new Error("down")]);
  assert.equal(await cache.get(), null);
});

test("kept sitemap: fresh for an hour, then made again; a failed refresh keeps the last good one", async () => {
  const cache = clockedCache([ok([40]), new Error("down"), ok([50])]);
  const first = await cache.get();
  assert.match(first, /teams\/40/);
  cache.advance(cache.FRESH - 1);
  assert.equal(await cache.get(), first);
  assert.equal(cache.calls(), 1);
  cache.advance(2);
  assert.equal(await cache.get(), first, "refresh failed: the last good list");
  assert.equal(cache.calls(), 2);
  const third = await cache.get();
  assert.match(third, /teams\/50/, "asked again on the next request");
});

test("kept sitemap: requests during a refresh share one read", async () => {
  const cache = clockedCache([ok()]);
  const all = await Promise.all([cache.get(), cache.get(), cache.get()]);
  assert.equal(cache.calls(), 1);
  assert.ok(all.every((xml) => xml === all[0] && xml !== null));
});

test("kept sitemap: a partial list never replaces a complete one and is asked again sooner", async () => {
  const cache = clockedCache([ok([40, 50]), partial([40]), partial([40])]);
  const complete = await cache.get();
  cache.advance(cache.FRESH);
  assert.equal(await cache.get(), complete);
  assert.equal(cache.calls(), 2);
  cache.advance(cache.PARTIAL - 1);
  assert.equal(await cache.get(), complete);
  assert.equal(cache.calls(), 2);
  cache.advance(1);
  await cache.get();
  assert.equal(cache.calls(), 3);

  const fresh = clockedCache([partial([40]), ok([40, 50])]);
  assert.match(await fresh.get(), /teams\/40/, "with nothing kept, a partial list (all listed pages certain) is served");
  fresh.advance(fresh.PARTIAL);
  assert.match(await fresh.get(), /teams\/50/);
});

test("crawler list: Next's own list kept in full, plus Googlebot, Daum and Kakao; people are not matched", () => {
  const config = load("../next.config").default;
  const { HTML_LIMITED_BOT_UA_RE } = loadDependency("next/dist/shared/lib/router/utils/html-bots.js");
  const bots = config.htmlLimitedBots;
  assert.ok(bots.source.startsWith(`${HTML_LIMITED_BOT_UA_RE.source}|`), "replaces the default list, so it must contain it");
  assert.equal(bots.flags, HTML_LIMITED_BOT_UA_RE.flags);
  for (const ua of [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (Linux; Android 6.0.1; Nexus 5X Build/MMB29P) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; Yeti/1.1; +https://naver.me/spd)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "Mozilla/5.0 (compatible; Daum/4.1; +http://cs.daum.net/faq/15/4118.html?faqId=28966)",
    "facebookexternalhit/1.1; kakaotalk-scrap/1.0; +https://devtalk.kakao.com/t/scrap/33984",
    "Twitterbot/1.0",
  ]) assert.ok(bots.test(ua), ua);
  for (const ua of [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; Cubot KingKong) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 KAKAOTALK 10.8.0",
  ]) assert.equal(bots.test(ua), false, ua);
});

test("page metadata names the shared-link image (a page's own Open Graph replaces the layout's)", () => {
  const { pageMetadata, NOINDEX } = load("@/lib/seo/metadata");
  const meta = pageMetadata({ title: "x", indexing: NOINDEX });
  same(meta.openGraph.images, [{ url: "/opengraph-image.png", width: 1200, height: 630, alt: "KickTab - 해외 축구의 모든 순간, 한 탭에서" }]);
  same(meta.twitter.images, ["/opengraph-image.png"]);
  const alt = fs.readFileSync(path.join(root, "app/opengraph-image.alt.txt"), "utf8").trim();
  assert.equal(meta.openGraph.images[0].alt, alt);
});

const MALFORMED = [
  { data: { teams: [], tables: [] } }, // no meta (Codex N2)
  { data: { teams: [40], tables: [] }, meta: {} },
  { data: { teams: ["40"], tables: [] }, meta: { partial: [] } },
  { data: { teams: [40], tables: [{ league: 39, season: 2026, types: "goals", stages: [] }] }, meta: { partial: [] } },
  { data: { teams: [40] }, meta: { partial: [] } },
  null,
  "<html>gateway</html>",
];

test("kept sitemap: an answer that is not the list is a failed read — first read null, later the last good one (Codex N2)", async () => {
  for (const bad of MALFORMED) {
    const first = clockedCache([bad]);
    assert.equal(await first.get(), null, JSON.stringify(bad));
    const later = clockedCache([ok([40]), bad]);
    const good = await later.get();
    later.advance(later.FRESH);
    assert.equal(await later.get(), good, JSON.stringify(bad));
    assert.equal(later.calls(), 2);
  }
});

test("kept sitemap: outside caches keep it only until this server makes it again (Codex N3)", async () => {
  const cache = clockedCache([ok(), new Error("down")]);
  assert.equal((await cache.copy()).maxAge, 600, "complete: 10 minutes at most");
  cache.advance(cache.FRESH - 120_000);
  assert.equal((await cache.copy()).maxAge, 120, "until the next refresh");
  cache.advance(120_000);
  assert.equal((await cache.copy()).maxAge, 0, "served after a failed refresh: not kept outside");
  const partialOnly = clockedCache([partial()]);
  assert.equal((await partialOnly.copy()).maxAge, 300, "partial: 5 minutes");
  const keptAfterPartial = clockedCache([ok(), partial()]);
  await keptAfterPartial.get();
  keptAfterPartial.advance(keptAfterPartial.FRESH);
  assert.equal((await keptAfterPartial.copy()).maxAge, 300, "complete kept while a partial list is asked again in 5 minutes");
});

test("kept sitemap: a clock that goes back never makes a copy fresher (Codex N5)", async () => {
  const cache = clockedCache([partial(), new Error("down")]);
  assert.equal((await cache.copy()).maxAge, 300);
  cache.advance(-60 * 60_000);
  // Treated as expired: asked again, and the copy served after that failed is not kept outside.
  assert.equal((await cache.copy()).maxAge, 0);
  assert.equal(cache.calls(), 2);
  const source = fs.readFileSync(path.join(root, "lib/seo/sitemap.ts"), "utf8");
  assert.ok(source.includes("now: () => number = () => performance.now()"), "monotonic clock by default");
});
