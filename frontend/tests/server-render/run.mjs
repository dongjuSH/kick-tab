/* Server render check (SEO B, C and D, guide §10.6) against the production build.
 *
 *   npm run build && npm run test:render
 *
 * Starts `next start` with BACKEND_ORIGIN pointing at a small relay in this file. The relay
 * passes requests on to a running local backend (BACKEND_UPSTREAM, default
 * http://127.0.0.1:8000; its schedulers must be off) and can break chosen paths: an error
 * status, a delay, or a body that is not JSON. Every request the Next server sends is recorded,
 * so the test also checks that server reads carry the stored-only header and never the
 * visitor's cookie. Only GETs reach the backend; nothing is written. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";
import path from "node:path";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";

const APP = fileURLToPath(new URL("../..", import.meta.url));
const UPSTREAM = (process.env.BACKEND_UPSTREAM ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
const RELAY_PORT = Number(process.env.RENDER_RELAY_PORT ?? 3199);
const APP_PORT = Number(process.env.RENDER_APP_PORT ?? 3198);
const BASE = `http://127.0.0.1:${APP_PORT}`;
const UA = {
  person: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
  googlebot: "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
  yeti: "Mozilla/5.0 (compatible; Yeti/1.1; +https://naver.me/spd)",
};

/** Path rules: [test(pathAndQuery) → { status?, delay?, body? }]. */
let faults = [];
let seen = [];

const relay = http.createServer(async (req, res) => {
  seen.push({ url: req.url, method: req.method, headers: req.headers });
  const fault = faults.find((rule) => rule.match(req.url));
  if (fault?.delay) await new Promise((resolve) => setTimeout(resolve, fault.delay));
  if (fault?.status || fault?.body !== undefined) {
    res.writeHead(fault.status ?? 200, { "Content-Type": fault.body === undefined ? "application/json" : "text/plain" });
    res.end(fault.body ?? JSON.stringify({ error: { code: "INTERNAL_ERROR", message: "테스트 오류" } }));
    return;
  }
  try {
    const upstream = await fetch(UPSTREAM + req.url, {
      method: req.method,
      headers: Object.fromEntries(Object.entries(req.headers).filter(([key]) => key !== "host" && key !== "connection")),
    });
    res.writeHead(upstream.status, { "Content-Type": upstream.headers.get("content-type") ?? "application/json" });
    res.end(Buffer.from(await upstream.arrayBuffer()));
  } catch {
    res.writeHead(502).end();
  }
});

let app;
/** What the Next server printed. */
let log = "";

before(async () => {
  const health = await fetch(`${UPSTREAM}/api/v1/competitions`).catch(() => null);
  assert.ok(health?.ok, `a local backend must answer at ${UPSTREAM}`);
  await new Promise((resolve) => relay.listen(RELAY_PORT, "127.0.0.1", resolve));
  app = spawn(process.execPath, [path.join(APP, "node_modules/next/dist/bin/next"), "start", "--hostname", "127.0.0.1", "-p", String(APP_PORT)], {
    cwd: APP,
    env: { ...process.env, BACKEND_ORIGIN: `http://127.0.0.1:${RELAY_PORT}` },
    stdio: ["ignore", "pipe", "pipe"],
  });
  for (const stream of [app.stdout, app.stderr]) stream.on("data", (chunk) => (log += chunk));
  for (let i = 0; i < 100; i++) {
    if (await fetch(`${BASE}/terms`).then((r) => r.ok, () => false)) return;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  assert.fail("next start did not answer");
});

after(() => {
  app?.kill();
  relay.close();
});

beforeEach(() => {
  faults = [];
  seen = [];
});

const fault = (pattern, rule) => faults.push({ match: (url) => pattern.test(url), ...rule });

async function page(pathname, { ua = UA.person, headers = {} } = {}) {
  const response = await fetch(BASE + pathname, { headers: { "User-Agent": ua, ...headers }, redirect: "manual" });
  const raw = await response.text();
  return { status: response.status, headers: response.headers, raw, html: raw.replace(/<script[\s\S]*?<\/script>/g, "") };
}

const count = (html, re) => (html.match(re) ?? []).length;
const backendReads = () => seen.filter((r) => r.url.startsWith("/api/v1/"));

for (const [who, ua] of Object.entries(UA)) {
  test(`${who}: main, standings and team pages carry their content in the HTML`, async () => {
    const home = await page("/", { ua });
    assert.equal(home.status, 200);
    assert.match(home.html, /id="schedule-title"[^>]*>전체 경기 일정</);
    assert.ok(count(home.html, /원문 보기 ↗/g) > 0, "news cards");
    assert.ok(count(home.html, /aria-label="[^"]+ 상위 \d+팀"/g) === 1, "league summary");

    const standings = await page("/standings", { ua });
    assert.equal(standings.status, 200);
    assert.ok(count(standings.html, /href="\/teams\/\d+"/g) >= 20, "table rows with team links");

    const team = await page("/teams/40", { ua });
    assert.equal(team.status, 200);
    assert.match(team.html, /<h1 id="team-name"[^>]*>[^<]+</);
    assert.ok(count(team.html, /href="\/matches\/\d+"/g) > 0, "team matches");
    assert.equal(/noindex/.test(home.raw + standings.raw + team.raw), false);
  });
}

test("server reads ask for stored data only and never pass the visitor's cookie", async () => {
  await page("/teams/40", { headers: { Cookie: "kt_access=visitor-token" } });
  await page("/");
  const reads = backendReads();
  assert.ok(reads.length > 3);
  for (const read of reads) {
    assert.equal(read.method, "GET", read.url);
    assert.equal(read.headers["x-kicktab-stored-only"], "1", read.url);
    assert.equal(read.headers.cookie, undefined, read.url);
    assert.equal(read.headers.authorization, undefined, read.url);
  }
});

test("pages that do not exist answer 404 before rendering", async () => {
  for (const pathname of ["/teams/999999999", "/matches/999999999", "/standings?league=99999", "/standings?season=1990"]) {
    const result = await page(pathname);
    assert.equal(result.status, 404, pathname);
    assert.match(result.raw, /noindex/, pathname);
    assert.match(result.html, /페이지를 찾을 수 없습니다/, pathname);
  }
});

// Production runs `next start --hostname 127.0.0.1` behind Caddy, which adds X-Forwarded-Proto:
// https. The not-found rewrite must stay inside this server there too (it once went out as an
// outside request to https://localhost and answered 500).
test("behind the HTTPS proxy a page that does not exist is still 404", async () => {
  for (const pathname of ["/teams/999999999", "/teams/abc", "/matches/999999999", "/standings?league=99999"]) {
    const result = await page(pathname, { headers: { "X-Forwarded-Proto": "https", "X-Forwarded-Host": "kicktab.app" } });
    assert.equal(result.status, 404, pathname);
    assert.match(result.html, /페이지를 찾을 수 없습니다/, pathname);
  }
  const team = await page("/teams/40", { headers: { "X-Forwarded-Proto": "https", "X-Forwarded-Host": "kicktab.app" } });
  assert.equal(team.status, 200, "a real team still renders behind the proxy");
});

test("a malformed address is 404 without asking the backend", async () => {
  for (const pathname of ["/teams/abc", "/teams/0", "/matches/1e3", "/standings?league=abc", "/standings?season=-1"]) {
    seen = [];
    const result = await page(pathname);
    assert.equal(result.status, 404, pathname);
    assert.equal(seen.filter((r) => r.url.startsWith("/api/v1/page-status")).length, 0, pathname);
  }
});

test("a backend error or no answer is 503 with Retry-After, never 404", async () => {
  fault(/^\/api\/v1\/page-status/, { status: 500 });
  for (const pathname of ["/teams/40", "/matches/1", "/standings"]) {
    const result = await page(pathname);
    assert.equal(result.status, 503, pathname);
    assert.equal(result.headers.get("retry-after"), "60");
    assert.match(result.headers.get("cache-control") ?? "", /no-store/);
    assert.match(result.html, /잠시 페이지를 불러올 수 없습니다/);
    assert.match(result.raw, /noindex/);
  }
});

test("a slow status answer is 503 (timeout), not 404", async () => {
  fault(/^\/api\/v1\/page-status/, { delay: 2_500 });
  const started = Date.now();
  const result = await page("/teams/40");
  assert.equal(result.status, 503);
  assert.ok(Date.now() - started < 2_400, "answered at the proxy timeout");
});

test("people and crawlers get the same status", async () => {
  fault(/^\/api\/v1\/page-status/, { status: 500 });
  for (const ua of Object.values(UA)) assert.equal((await page("/teams/40", { ua })).status, 503);
  faults = [];
  for (const ua of Object.values(UA)) assert.equal((await page("/teams/999999999", { ua })).status, 404);
});

test("status OK but the team read fails: 200 with the area's error message, never empty", async () => {
  fault(/^\/api\/v1\/teams\/40(\?|$)/, { status: 500 });
  const result = await page("/teams/40");
  assert.equal(result.status, 200);
  assert.match(result.html, /팀 정보를 불러오지 못했습니다/);
  assert.equal(/noindex/.test(result.raw), false);
});

test("status OK but the read is not JSON or too slow: the area's error message", async () => {
  fault(/^\/api\/v1\/standings\?/, { body: "<html>proxy error</html>" });
  const broken = await page("/standings");
  assert.equal(broken.status, 200);
  assert.match(broken.html, /순위를 불러오지 못했습니다|정보를 불러오지 못했습니다/);
  faults = [];
  fault(/^\/api\/v1\/teams\/40\/fixtures/, { delay: 3_500 });
  const slow = await page("/teams/40");
  assert.equal(slow.status, 200);
  assert.match(slow.html, /<h1 id="team-name"/);
  assert.match(slow.html, /불러오지 못했습니다/);
});

test("main page: a news failure stays in the news area", async () => {
  fault(/^\/api\/v1\/news\?/, { status: 500 });
  const result = await page("/");
  assert.equal(result.status, 200);
  assert.match(result.html, /뉴스를 불러오지 못했습니다/);
  assert.match(result.html, /id="schedule-title"/);
  assert.ok(count(result.html, /aria-label="[^"]+ 상위 \d+팀"/g) === 1, "league summary still shown");
});

test("main page: a backend outage is still 200 with each area's error", async () => {
  fault(/^\/api\/v1\//, { status: 500 });
  const result = await page("/");
  assert.equal(result.status, 200);
  assert.match(result.html, /뉴스를 불러오지 못했습니다/);
  assert.match(result.html, /리그 순위를 불러오지 못했습니다/);
});

test("router prefetches are not checked; the visit itself is", async () => {
  await fetch(`${BASE}/teams/999999999`, { headers: { RSC: "1", "Next-Router-Prefetch": "1" } });
  assert.equal(seen.filter((r) => r.url.startsWith("/api/v1/page-status")).length, 0);
  const visit = await fetch(`${BASE}/teams/999999999`, { headers: { RSC: "1" } });
  assert.equal(visit.status, 404);
});

test("the main page follows the URL: a team view and an out-of-period date", async () => {
  const teamView = await page("/?team=40");
  assert.equal(teamView.status, 200);
  assert.match(teamView.html, /id="schedule-title"[^>]*>팀 경기 일정</);
  assert.ok(seen.some((r) => r.url.startsWith("/api/v1/fixtures/team?team=40")));
  seen = [];
  const outside = await page("/?date=2000-01-01");
  assert.equal(outside.status, 200);
  assert.equal(seen.filter((r) => r.url.startsWith("/api/v1/fixtures?date=")).length, 0, "never asked");
});

test("the plain standings address is checked as the default league (Codex N1)", async () => {
  fault(/^\/api\/v1\/page-status\?(?=.*kind=standings)(?=.*[?&]league=39(&|$))/, { status: 500 });
  for (const pathname of ["/standings", "/standings?league=", "/standings?league=39", "/standings?season=2025"]) {
    assert.equal((await page(pathname)).status, 503, pathname);
  }
  assert.equal((await page("/standings?league=140")).status, 200, "another league is not affected");
});

test("a status answer that is not the backend's own is 503 (Codex N2)", async () => {
  fault(/^\/api\/v1\/page-status/, { status: 200, body: "<html>gateway</html>" });
  assert.equal((await page("/teams/40")).status, 503);
  faults = [];
  fault(/^\/api\/v1\/page-status/, { status: 404, body: "<html>not here</html>" });
  assert.equal((await page("/teams/40")).status, 503, "an HTML 404 in between is never 'no such team'");
});

// ---------------------------------------------------------------- SEO C: metadata, robots, sitemap

const SITE = "https://kicktab.app";
const BOTS = {
  googlebot: UA.googlebot,
  yeti: UA.yeti,
  bingbot: "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
  kakao: "facebookexternalhit/1.1; kakaotalk-scrap/1.0; +https://devtalk.kakao.com/t/scrap/33984",
};
const decode = (text) => text.replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#x27;|&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">");

/** The page's metadata as a crawler reads it: from <head> only (bots) or the whole page. */
function meta(raw, { headOnly = true } = {}) {
  const part = headOnly ? raw.slice(0, raw.indexOf("</head>")) : raw;
  const all = (re) => [...part.matchAll(re)].map((m) => decode(m[1]));
  return {
    titles: all(/<title>([^<]*)<\/title>/g),
    canonicals: all(/<link rel="canonical" href="([^"]*)"/g),
    robots: all(/<meta name="robots" content="([^"]*)"/g),
    ogTitles: all(/<meta property="og:title" content="([^"]*)"/g),
    ogUrls: all(/<meta property="og:url" content="([^"]*)"/g),
    ogImages: all(/<meta property="og:image" content="([^"]*)"/g),
    twitterTitles: all(/<meta name="twitter:title" content="([^"]*)"/g),
  };
}

/** Addresses compared as URLs ("https://kicktab.app" and ".../" are the same address). */
const href = (value) => new URL(value).href;

function assertIndexed(m, canonical, label) {
  assert.equal(m.titles.length, 1, `${label}: one title`);
  assert.deepEqual(m.canonicals.map(href), [href(SITE + canonical)], `${label}: canonical`);
  assert.deepEqual(m.robots, [], `${label}: no robots tag`);
  assert.deepEqual(m.ogTitles, m.titles, `${label}: og:title`);
  assert.deepEqual(m.twitterTitles, m.titles, `${label}: twitter:title`);
  assert.deepEqual(m.ogUrls.map(href), [href(SITE + canonical)], `${label}: og:url`);
  assert.deepEqual(m.ogImages, [`${SITE}/opengraph-image.png`], `${label}: shared-link image kept`);
}

function assertHidden(m, label) {
  assert.equal(m.titles.length, 1, `${label}: one title`);
  assert.deepEqual(m.canonicals, [], `${label}: no canonical`);
  assert.equal(m.robots.length, 1, `${label}: one robots tag`);
  assert.match(m.robots[0], /noindex/, label);
}

test("C: search and preview bots get title, canonical and Open Graph in <head>, once", async () => {
  for (const [who, ua] of Object.entries(BOTS)) {
    const team = meta((await page("/teams/40?tab=squad", { ua })).raw);
    assertIndexed(team, "/teams/40", `${who} team`);
    assert.match(team.titles[0], /^\S.* 경기 일정·결과·선수단 \| 킥탭$/, who);
    const standings = meta((await page("/standings?type=assists&league=39&utm_source=x", { ua })).raw);
    assertIndexed(standings, "/standings?league=39&season=2026&type=assists", `${who} standings`);
    assert.equal(standings.titles[0], "프리미어리그(EPL) 순위·도움 순위 2026-27 | 킥탭", who);
    const home = meta((await page("/", { ua })).raw);
    assertIndexed(home, "/", `${who} home`);
    assert.equal(home.titles[0], "KickTab(킥탭) — 해외 축구 일정·결과·순위");
  }
});

test("C: people get the same metadata once (streamed after the shell)", async () => {
  const team = meta((await page("/teams/40")).raw, { headOnly: false });
  assertIndexed(team, "/teams/40", "person team");
  const stage = meta((await page("/standings?league=2&season=2025&stage=r16&type=saves")).raw, { headOnly: false });
  assertIndexed(stage, "/standings?league=2&season=2025&stage=r16&type=saves", "person stage");
  assert.equal(stage.titles[0], "UEFA 챔피언스리그(챔스) 16강 대진·시즌 선방 순위 2025-26 | 킥탭");
});

test("C: list pages state their metadata per request; searches and views are not indexed", async () => {
  const ua = UA.googlebot;
  assertIndexed(meta((await page("/teams?league=140&page=2", { ua })).raw), "/teams?league=140&page=2", "teams league page");
  assertIndexed(meta((await page("/teams?q=", { ua })).raw), "/teams", "blank search");
  assertIndexed(meta((await page("/results?competitions=39", { ua })).raw), "/results?season=2026&competitions=39", "results");
  assertIndexed(meta((await page("/image-credits?page=2", { ua })).raw), "/image-credits?page=2", "image credits page");
  for (const pathname of [
    "/teams?q=%EB%A7%A8%EC%8B%9C", "/teams?team=50", "/teams?league=45", "/teams?page=x",
    "/results?team=40", "/results?competitions=39,140", "/image-credits?q=a", "/image-credits?player=1",
    // Not offered: the API answers 404 / 422 and the screen says so (Codex N1).
    "/results?season=1990", "/results?season=2026&competitions=99999",
    // Beyond the API's last page (422, Codex N4).
    "/results?season=2026&page=10001",
    "/?date=2026-12-05", "/?team=40", "/standings?league=2&stage=zzz", "/standings?league=39&type=fouls",
    "/login", "/signup", "/password-reset", "/mypage", "/admin", "/news/original?id=1",
  ]) {
    const result = await page(pathname, { ua });
    assert.equal(result.status, 200, pathname);
    assertHidden(meta(result.raw), pathname);
  }
});

test("C: legal pages and the match page carry their own canonical", async () => {
  const ua = UA.googlebot;
  for (const pathname of ["/terms", "/privacy", "/privacy/consent"]) assertIndexed(meta((await page(pathname, { ua })).raw), pathname, pathname);
  const team = await page("/teams/40", { ua });
  const id = team.html.match(/href="\/matches\/(\d+)"/)[1];
  assertIndexed(meta((await page(`/matches/${id}?tab=lineups`, { ua })).raw), `/matches/${id}`, "match");
});

test("C: metadata and page body read the same stored data once", async () => {
  await page("/teams/40", { ua: UA.googlebot });
  assert.equal(backendReads().filter((r) => /^\/api\/v1\/teams\/40$/.test(r.url)).length, 1, "team overview");
  seen = [];
  await page("/standings?league=39", { ua: UA.googlebot });
  assert.equal(backendReads().filter((r) => r.url === "/api/v1/seasons").length, 1, "seasons");
  assert.equal(backendReads().filter((r) => r.url === "/api/v1/competitions").length, 1, "competitions");
  for (const read of backendReads()) assert.equal(read.headers["x-kicktab-stored-only"], "1", read.url);
});

test("C: a failed metadata read gives the general title, keeps what the address tells, adds no noindex", async () => {
  fault(/^\/api\/v1\/teams\/40$/, { status: 500 });
  const team = await page("/teams/40", { ua: UA.googlebot });
  assert.equal(team.status, 200);
  const m = meta(team.raw);
  assertIndexed(m, "/teams/40", "team read failed");
  assert.equal(m.titles[0], "팀 정보 | 킥탭");
  faults = [];
  fault(/^\/api\/v1\/seasons$/, { status: 500 });
  const plain = meta((await page("/standings?league=39", { ua: UA.googlebot })).raw);
  assert.deepEqual([plain.titles, plain.canonicals, plain.robots], [["리그 순위 | 킥탭"], [], []], "season unknown: no canonical");
  assertIndexed(meta((await page("/standings?league=39&season=2025", { ua: UA.googlebot })).raw), "/standings?league=39&season=2025", "explicit season");
  faults = [];
  fault(/^\/api\/v1\//, { status: 500 });
  assertHidden(meta((await page("/login", { ua: UA.googlebot })).raw), "login stays noindex");
  assertHidden(meta((await page("/teams?q=a", { ua: UA.googlebot })).raw), "search stays noindex");
});

test("C: the main page names the site for search results", async () => {
  const home = await page("/");
  const blocks = [...home.raw.matchAll(/<script type="application\/ld\+json">([^<]*)<\/script>/g)].map((m) => JSON.parse(m[1]));
  assert.deepEqual(blocks, [{ "@context": "https://schema.org", "@type": "WebSite", name: "KickTab", alternateName: ["킥탭"], url: `${SITE}/` }]);
  assert.equal((await page("/teams/40")).raw.includes("application/ld+json"), false);
});

test("the site icon search results can use: a square PNG of 192px (a multiple of 48) in <head>", async () => {
  // Google shows a site's icon in results only when it is square and a multiple of 48px; the
  // 16/32px favicon.ico alone left the default globe. Same approved design (Figma 264:1430).
  const head = (await page("/", { ua: UA.googlebot })).raw.split("</head>")[0];
  const links = [...head.matchAll(/<link rel="(icon|apple-touch-icon)"[^>]*>/g)].map((m) => m[0]);
  const find = (rel, size) => links.find((l) => l.startsWith(`<link rel="${rel}"`) && l.includes(`sizes="${size}"`));
  for (const [rel, size, side] of [["icon", "192x192", 192], ["apple-touch-icon", "180x180", 180]]) {
    const link = find(rel, size);
    assert.ok(link, `${rel} ${size} in <head>: ${links.join(" ")}`);
    assert.match(link, /type="image\/png"/);
    const response = await fetch(BASE + decode(link.match(/href="([^"]+)"/)[1]));
    assert.equal(response.status, 200);
    assert.equal(response.headers.get("content-type"), "image/png");
    const png = Buffer.from(await response.arrayBuffer());
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [side, side], `${rel} is ${side}px square`);
  }
  assert.ok(links.some((l) => l.includes("/favicon.ico")), "the tab icon stays");
});

test("C: robots.txt allows everything and names the sitemap", async () => {
  const robots = await fetch(`${BASE}/robots.txt`);
  assert.equal(robots.status, 200);
  const text = await robots.text();
  assert.match(text, /User-Agent: \*\nAllow: \/\n/i);
  assert.equal(/Disallow/i.test(text), false);
  assert.match(text, /Sitemap: https:\/\/kicktab\.app\/sitemap\.xml/);
});

// Runs before any sitemap is kept in this server process.
test("C: no sitemap kept and the list cannot be read: 503, never an empty sitemap", async () => {
  fault(/^\/api\/v1\/sitemap$/, { status: 500 });
  const failed = await fetch(`${BASE}/sitemap.xml`);
  assert.equal(failed.status, 503);
  assert.equal(failed.headers.get("retry-after"), "60");
  for (const body of ["<html>gateway</html>", JSON.stringify({ data: { teams: [], tables: [] } })]) {
    faults = [];
    fault(/^\/api\/v1\/sitemap$/, { status: 200, body });
    const broken = await fetch(`${BASE}/sitemap.xml`);
    assert.equal(broken.status, 503, `an answer that is not the list (Codex N2): ${body}`);
    assert.equal(broken.headers.get("retry-after"), "60");
  }
});

test("C: a partial list is kept outside for 5 minutes at most (Codex N3)", async () => {
  const list = await (await fetch(`${UPSTREAM}/api/v1/sitemap`)).json();
  fault(/^\/api\/v1\/sitemap$/, { status: 200, body: JSON.stringify({ ...list, meta: { partial: ["teams"] } }) });
  const response = await fetch(`${BASE}/sitemap.xml`);
  assert.equal(response.status, 200);
  const maxAge = Number(/max-age=(\d+)/.exec(response.headers.get("cache-control"))[1]);
  assert.ok(maxAge > 0 && maxAge <= 300, `max-age ${maxAge}`);
});

test("C: every sitemap address answers 200, is indexable and is its own canonical", async () => {
  const response = await fetch(`${BASE}/sitemap.xml`);
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type"), /application\/xml/);
  const xml = await response.text();
  assert.equal(/&(?!amp;|lt;|gt;|quot;|apos;)/.test(xml), false, "escaped once");
  assert.equal(xml.includes("lastmod"), false);
  const locs = [...xml.matchAll(/<loc>([^<]*)<\/loc>/g)].map((m) => decode(m[1]));
  assert.equal(new Set(locs).size, locs.length, "no duplicates");
  assert.ok(locs.length > 100, `${locs.length} addresses`);
  for (const path of ["/", "/teams", "/terms", "/standings?league=39&season=2026", "/standings?league=2&season=2025&stage=final", "/teams/40"]) {
    assert.ok(locs.includes(SITE + path), path);
  }
  // SEO D: matches and the first pages of past results. Every address but the matches is
  // opened; the ~7,600 matches are checked as a set against the database in the backend tests
  // (test_sitemap_db), here by a sample from both ends and the middle (Codex design review).
  for (const path of ["/results?season=2026", "/results?season=2025&competitions=39"]) assert.ok(locs.includes(SITE + path), path);
  const matches = locs.filter((loc) => /\/matches\/\d+$/.test(loc));
  assert.ok(matches.length > 1000, `${matches.length} matches`);
  const sample = [...matches.slice(0, 3), ...matches.slice(Math.floor(matches.length / 2), Math.floor(matches.length / 2) + 2), ...matches.slice(-3)];
  for (const loc of [...locs.filter((loc) => !matches.includes(loc)), ...sample]) {
    assert.ok(loc.startsWith(`${SITE}/`), loc);
    const pathname = loc.slice(SITE.length);
    const result = await page(pathname, { ua: UA.googlebot });
    assert.equal(result.status, 200, pathname);
    assertIndexed(meta(result.raw), pathname, pathname);
    if (pathname.startsWith("/results")) assert.ok(count(result.html, /href="\/matches\/\d+"/g) > 0, `${pathname}: listed first page shows matches`);
  }
  // Kept: a later list failure still serves the last good sitemap.
  fault(/^\/api\/v1\/sitemap$/, { status: 500 });
  const kept = await fetch(`${BASE}/sitemap.xml`);
  assert.equal(kept.status, 200);
  assert.equal(await kept.text(), xml);
});

// ---- SEO D ----------------------------------------------------------------------------------

const upstream = async (pathname) => (await fetch(UPSTREAM + pathname, { headers: { "X-KickTab-Stored-Only": "1" } })).json();
const readPaths = () => backendReads().map((r) => r.url.split("?")[0]);

test("D: a finished match carries its teams, score and title in the first HTML; the other areas wait for the browser", async () => {
  const [match] = (await upstream("/api/v1/results?season=2025")).data.matches;
  const name = (team) => team.nameKo ?? team.nameEn;
  for (const ua of [UA.person, UA.googlebot]) {
    seen = [];
    const result = await page(`/matches/${match.id}`, { ua });
    assert.equal(result.status, 200);
    assert.ok(decode(result.html).includes(name(match.home)) && decode(result.html).includes(name(match.away)), "both teams");
    assert.ok(result.html.includes(`${match.score.home} : ${match.score.away}`), "the score");
    assert.match(result.html, /불러오는 중/, "records, head-to-head and reviews: a placeholder until the browser");
    // Only the basic information and what surrounds the match are read while rendering
    // (records and head-to-head may fill
    // gaps from the provider, so they are never read here — Codex design review 3).
    // (The proxy's own existence check, `/page-status`, comes first — stored data too.)
    assert.deepEqual([...new Set(readPaths())].sort(),
      [`/api/v1/fixtures/${match.id}`, `/api/v1/fixtures/${match.id}/context`, "/api/v1/page-status"]);
    assert.equal(seen.filter((r) => r.url.startsWith("/api/v1/fixtures/")).length, 2, "metadata and body share one read");
  }
  const bot = meta((await page(`/matches/${match.id}`, { ua: UA.googlebot })).raw);
  assertIndexed(bot, `/matches/${match.id}`, "match");
  assert.deepEqual(bot.titles, [`${name(match.home)} ${match.score.home}-${match.score.away} ${name(match.away)} 경기 결과 | 킥탭`]);
});

test("D: a scheduled match is titled as a fixture; a failed read keeps the general title and the page", async () => {
  const ids = (await upstream("/api/v1/sitemap")).data.matches.slice(-40).reverse();
  let scheduled = null;
  for (const id of ids) {
    const info = (await upstream(`/api/v1/fixtures/${id}`)).data;
    if (info.match.status === "scheduled") {
      scheduled = info;
      break;
    }
  }
  assert.ok(scheduled, "a scheduled match among the newest");
  const name = (team) => team.nameKo ?? team.nameEn;
  const bot = meta((await page(`/matches/${scheduled.match.id}`, { ua: UA.googlebot })).raw);
  const [, month, day] = scheduled.match.kickoffDateKst.split("-").map(Number);
  const when = scheduled.match.timeConfirmed ? ` ${month}월 ${day}일` : "";
  assert.deepEqual(bot.titles, [`${name(scheduled.match.home)} vs ${name(scheduled.match.away)} 경기 일정${when} | 킥탭`]);
  fault(/^\/api\/v1\/fixtures\/\d+$/, { status: 500 });
  const failed = await page(`/matches/${scheduled.match.id}`, { ua: UA.googlebot });
  assert.equal(failed.status, 200);
  assertIndexed(meta(failed.raw), `/matches/${scheduled.match.id}`, "failed read");
  assert.deepEqual(meta(failed.raw).titles, ["경기 상세 | 킥탭"]);
});

test("B: a match links to its teams' recent matches, table and next matches in the first HTML", async () => {
  const [match] = (await upstream("/api/v1/results?season=2026")).data.matches.filter((m) => m.competition.id === 39);
  const context = (await upstream(`/api/v1/fixtures/${match.id}/context`)).data;
  const wanted = [...context.home.recent, ...context.away.recent]
    .filter((r) => r.pageAvailable && r.fixtureId !== match.id).map((r) => `/matches/${r.fixtureId}`);
  for (const next of [context.home.next, context.away.next]) if (next) wanted.push(`/matches/${next.id}`);
  assert.ok(wanted.length >= 8 && context.table);
  wanted.push(`/standings?league=39&amp;season=${context.table.season}`);
  for (const ua of Object.values(UA)) {
    const { html } = await page(`/matches/${match.id}`, { ua });
    for (const link of wanted) assert.ok(html.includes(`href="${link}"`), link);
  }
  // A failed read stays in its own area; the page, its title and score are still there.
  fault(/\/context$/, { status: 500 });
  const failed = await page(`/matches/${match.id}`, { ua: UA.googlebot });
  assert.equal(failed.status, 200);
  assert.match(failed.html, /최근 경기와 순위를 불러오지 못했습니다/);
  assert.ok(failed.html.includes(`${match.score.home} : ${match.score.away}`));
  assertIndexed(meta(failed.raw), `/matches/${match.id}`, "context failed");
});

test("D: past results carry the list, match links and real page links in the first HTML", async () => {
  for (const ua of [UA.person, UA.googlebot]) {
    seen = [];
    const first = await page("/results?season=2025", { ua });
    assert.equal(first.status, 200);
    assert.ok(count(first.html, /href="\/matches\/\d+"/g) >= 10, "match cards");
    assert.match(first.html, /href="\/results\?season=2025&amp;page=2"[^>]*aria-label="다음 페이지"|aria-label="다음 페이지"[^>]*href="\/results\?season=2025&amp;page=2"/, "next page link");
    assert.match(first.html, /aria-current="page"/);
    assert.deepEqual([...new Set(readPaths())].sort(), ["/api/v1/competitions", "/api/v1/results", "/api/v1/seasons"]);
    assert.equal(seen.filter((r) => r.url.startsWith("/api/v1/results")).length, 1, "metadata and body share one read");
  }
  const second = await page("/results?season=2025&page=2", { ua: UA.googlebot });
  assertIndexed(meta(second.raw), "/results?season=2025&page=2", "page 2");
  assert.match(second.html, /href="\/results\?season=2025"/, "back to page 1 (no page=1)");
  assert.match(second.html, /href="\/results\?season=2025&amp;page=3"/);
  assertIndexed(meta((await page("/results?season=2025", { ua: UA.googlebot })).raw), "/results?season=2025", "page 1");
});

test("D: only a past results page confirmed empty is noindex (Codex design review 1)", async () => {
  const beyond = await page("/results?season=2025&page=9999", { ua: UA.googlebot });
  assert.equal(beyond.status, 200);
  assertHidden(meta(beyond.raw), "past the last page");
  assert.match(beyond.html, /이 페이지에는 경기가 없습니다/);

  fault(/^\/api\/v1\/results\?season=2025&page=9999$/, { status: 503 });
  const notRead = await page("/results?season=2025&page=9999", { ua: UA.googlebot });
  assert.equal(notRead.status, 200, "the page stays 200 with the area's error");
  assertIndexed(meta(notRead.raw), "/results?season=2025&page=9999", "503: not confirmed empty");

  faults = [];
  const season = (await upstream("/api/v1/results?season=2025")).data.season;
  const unconfirmed = { data: { season, team: null, matches: [] }, meta: { page: 9999, size: 10, total: 120, updatedAt: null, failedCompetitionIds: [39] } };
  fault(/^\/api\/v1\/results\?season=2025&page=9999$/, { status: 200, body: JSON.stringify(unconfirmed) });
  const partial = await page("/results?season=2025&page=9999", { ua: UA.googlebot });
  assertIndexed(meta(partial.raw), "/results?season=2025&page=9999", "unconfirmed competitions: not confirmed empty");
});

// ---- SEO 1단계: the content is inside <main>, without scripts (docs/seo-improve-plan.md) -------

/** What a reader without scripts gets in <main>: a streamed part would sit in a hidden block
 * after the footer instead (`<div hidden id="S:…">`), which the tests above cannot tell apart. */
function mainOf(result) {
  const start = result.html.indexOf("<main");
  const end = result.html.indexOf("</main>");
  assert.ok(start >= 0 && end > start, "one <main>");
  return decode(result.html.slice(start, end));
}

test("1단계: every public page carries its content and links inside <main>, for people and crawlers", async () => {
  const name = (team) => team.nameKo ?? team.nameEn;
  const [match] = (await upstream("/api/v1/results?season=2025")).data.matches;
  const team = (await upstream("/api/v1/teams/33")).data;
  const list = (await upstream("/api/v1/teams?league=140&page=2")).data;
  const table = (await upstream("/api/v1/standings?league=39&season=2026")).data;
  assert.ok(list.length > 0 && JSON.stringify(table).includes("rank"));
  for (const [who, ua] of Object.entries(UA)) {
    const pages = Object.fromEntries(
      await Promise.all(
        Object.entries({ home: "/", standings: "/standings?league=39&season=2026", team: "/teams/33", match: `/matches/${match.id}`, results: "/results?season=2025", teams: "/teams?league=140&page=2" }).map(
          async ([key, pathname]) => [key, mainOf(await page(pathname, { ua }))],
        ),
      ),
    );
    assert.match(pages.home, /id="schedule-title"[^>]*>전체 경기 일정</, `${who} home`);
    assert.ok(count(pages.home, /aria-label="[^"]+ 상위 \d+팀"/g) === 1, `${who} home standings`);
    assert.ok(count(pages.home, /원문 보기 ↗/g) > 0, `${who} home news`);
    assert.ok(count(pages.standings, /href="\/teams\/\d+"/g) >= 20, `${who} table`);
    assert.match(pages.standings, /<h1[^>]*>프리미어리그\(EPL\) 순위 2026-27<\/h1>/, `${who} heading`);
    assert.ok(pages.team.includes(`>${name(team.team)}</h1>`), `${who} team`);
    assert.match(pages.team, /맨유/, `${who} the name fans use`);
    assert.ok(count(pages.team, /href="\/matches\/\d+"/g) > 0, `${who} team matches`);
    assert.ok(pages.match.includes(name(match.home)) && pages.match.includes(name(match.away)), `${who} match teams`);
    assert.ok(pages.match.includes(`${match.score.home} : ${match.score.away}`), `${who} score`);
    assert.ok(count(pages.results, /href="\/matches\/\d+"/g) >= 10, `${who} results`);
    for (const item of list) assert.ok(pages.teams.includes(`href="/teams/${item.team.id}"`), `${who} team list ${item.team.id}`);
  }
});

const SCHEDULE_FAILED = /경기 일정을 확인하지 못했습니다/;

test("1단계: one slow area never holds the main page past its limit; the others are sent in place", async () => {
  fault(/^\/api\/v1\/news\?/, { delay: 4_000 });
  let started = Date.now();
  const news = await page("/");
  assert.ok(Date.now() - started < 2_500, `answered in ${Date.now() - started}ms`);
  assert.equal(news.status, 200);
  const main = mainOf(news);
  assert.ok(count(main, /aria-label="[^"]+ 상위 \d+팀"/g) === 1, "league summary in place");
  assert.match(main, /뉴스를 불러오지 못했습니다/, "the slow area says so; the browser asks again");

  // The schedule needs two reads in a row: the second gets only what the first left of the limit.
  faults = [];
  seen = [];
  fault(/^\/api\/v1\/fixtures/, { delay: 1_200 });
  started = Date.now();
  const schedule = mainOf(await page("/"));
  assert.ok(Date.now() - started < 2_200, `two full waits are 2400ms: answered in ${Date.now() - started}ms`);
  assert.equal(count(seen.map((r) => r.url).join("\n"), /^\/api\/v1\/fixtures\?date=/gm), 1, "the second read was under way");
  assert.match(schedule, SCHEDULE_FAILED, "the schedule says so");
  assert.ok(count(schedule, /원문 보기 ↗/g) > 0, "news in place");

  // The first read alone uses the limit up: the second is never sent.
  faults = [];
  seen = [];
  fault(/^\/api\/v1\/fixtures/, { delay: 2_000 });
  assert.match(mainOf(await page("/")), SCHEDULE_FAILED);
  assert.equal(seen.some((r) => r.url.startsWith("/api/v1/fixtures?date=")), false, "nothing sent past the limit");

  // The limit is this page's own: another page keeps the common read limit.
  faults = [];
  fault(/^\/api\/v1\/teams\/40\/fixtures/, { delay: 2_000 });
  assert.ok(count(mainOf(await page("/teams/40")), /href="\/matches\/\d+"/g) > 0, "a 2s read still arrives elsewhere");
});

test("1단계: the standings title and heading name the competition alike, whatever the list states", async () => {
  const list = await upstream("/api/v1/competitions");
  const changed = list.data.map((c) => (c.id === 39 ? { ...c, nameKo: null, shortName: "PL short" } : c));
  for (const data of [changed, list.data.filter((c) => c.id !== 39)]) {
    faults = [];
    fault(/^\/api\/v1\/competitions$/, { status: 200, body: JSON.stringify({ ...list, data }) });
    const result = await page("/standings?league=39&season=2026", { ua: UA.googlebot });
    const heading = /<h1[^>]*>([^<]*)<\/h1>/.exec(mainOf(result))[1];
    assert.deepEqual(meta(result.raw).titles, [`${heading} | 킥탭`]);
  }
});

test("1단계: the team list asks stored data once, and never for a search or an invalid condition", async () => {
  await page("/teams?league=39");
  assert.deepEqual(backendReads().map((r) => r.url), ["/api/v1/teams?league=39"]);
  assert.equal(backendReads()[0].headers["x-kicktab-stored-only"], "1");
  for (const pathname of ["/teams?q=a", "/teams?team=50", "/teams?league=45", "/teams?page=x"]) {
    seen = [];
    assert.equal((await page(pathname)).status, 200, pathname);
    assert.deepEqual(backendReads(), [], pathname);
  }
  fault(/^\/api\/v1\/teams(\?|$)/, { status: 500 });
  const failed = await page("/teams");
  assert.equal(failed.status, 200);
  assert.match(mainOf(failed), /정보를 불러오지 못했습니다/);
});

test("1단계: moving inside the site (RSC) keeps the 404 and 503 answers of a visit", async () => {
  const visit = (pathname) => fetch(BASE + pathname, { headers: { RSC: "1" } });
  assert.equal((await visit("/teams/33")).status, 200);
  for (const pathname of ["/teams/999999999", "/matches/999999999", "/standings?league=99999"]) assert.equal((await visit(pathname)).status, 404, pathname);
  fault(/^\/api\/v1\/page-status/, { delay: 2_500 });
  const slow = await visit("/matches/1");
  assert.equal(slow.status, 503);
  assert.equal(slow.headers.get("retry-after"), "60");
  assert.match(slow.headers.get("cache-control") ?? "", /no-store/);
});

test("1단계: no page reads the clock while prerendering (visits, moves and prefetches)", async () => {
  const prefetch = { RSC: "1", "Next-Router-Prefetch": "1" };
  // The forms Next's own router sends: the route tree, the page segment, and the page at run time.
  const kinds = { visit: {}, move: { RSC: "1" }, "runtime prefetch": { RSC: "1", "Next-Router-Prefetch": "2" }, "tree prefetch": { ...prefetch, "Next-Router-Segment-Prefetch": "/_tree" }, "page prefetch": prefetch };
  const segments = { "/": "/__PAGE__", "/teams/33": "/teams/$d$id/__PAGE__", "/matches/1506257": "/matches/$d$id/__PAGE__" };
  for (const [kind, headers] of Object.entries(kinds)) {
    for (const pathname of ["/", "/standings", "/teams/33", "/teams", "/results", "/matches/1506257"]) {
      seen = [];
      const segment = kind === "page prefetch" ? { "Next-Router-Segment-Prefetch": segments[pathname] ?? `${pathname}/__PAGE__` } : {};
      const response = await fetch(BASE + pathname, { headers: { ...headers, ...segment } });
      const body = await response.text();
      assert.equal(response.status, 200, `${kind} ${pathname}`);
      assert.match(response.headers.get("content-type"), kind === "visit" ? /text\/html/ : /text\/x-component/, `${kind} ${pathname}`);
      assert.ok(body.length > 0, `${kind} ${pathname}`);
      const checks = seen.filter((r) => r.url.startsWith("/api/v1/page-status")).length;
      if (headers["Next-Router-Prefetch"]) assert.equal(checks, 0, `${kind} ${pathname}: a prefetch is never checked`);
      else assert.equal(checks > 0, ["/standings", "/teams/33", "/matches/1506257"].includes(pathname), `${kind} ${pathname}`);
    }
  }
  assert.equal(/unstable value/.test(log), false, log.slice(log.indexOf("Error: Route"), log.indexOf("Error: Route") + 600));
});
