/* Server render rules (SEO B, guide §10.6): the proxy's address check, the main schedule date
 * the server and the browser both pick, the standings URL, the server-only GET and how a
 * failed read travels to the browser. Real TS modules, no network. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";
import { QueryClient } from "@tanstack/query-core";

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

test("proxy address check: malformed ids are 404 at once, valid ones ask the backend", () => {
  const { pageCheck } = loader()("@/lib/page-check");
  const check = (url) => {
    const parsed = new URL(url, "http://kt.test");
    return pageCheck(parsed.pathname, parsed.searchParams);
  };
  same(check("/teams/40"), { kind: "team", query: { id: "40" } });
  same(check("/matches/1234567"), { kind: "match", query: { id: "1234567" } });
  for (const url of ["/teams/abc", "/teams/0", "/teams/012", "/teams/1234567890", "/matches/1e3", "/matches/-1"]) {
    assert.equal(check(url), "not-found", url);
  }
  // Standings: read like the page (first value; empty = not given), only numbers asked.
  // Left out, empty or named: the default league is always checked (Codex N1).
  same(check("/standings"), { kind: "standings", query: { league: "39" } });
  same(check("/standings?league=39"), { kind: "standings", query: { league: "39" } });
  same(check("/standings?season=2025"), { kind: "standings", query: { league: "39", season: "2025" } });
  same(check("/standings?league=2&season=2025&stage=r16"), { kind: "standings", query: { league: "2", season: "2025" } });
  same(check("/standings?league=&season="), { kind: "standings", query: { league: "39" } });
  same(check("/standings?league=39&league=abc"), { kind: "standings", query: { league: "39" } });
  assert.equal(check("/standings?league=abc"), "not-found");
  assert.equal(check("/standings?season=-1"), "not-found");
  assert.equal(check("/teams"), null);
  assert.equal(check("/"), null);
});

test("main schedule date: the URL date inside the period, else today's or the next match day", () => {
  const { scheduleDate, periodKey, competitionIds, teamParam } = loader()("@/features/schedule/model");
  const period = {
    today: "2026-12-05", start: "2026-12-02", end: "2026-12-08",
    dates: [
      { date: "2026-12-03", competitionIds: [39], unknownCompetitionIds: [] },
      { date: "2026-12-06", competitionIds: [78], unknownCompetitionIds: [] },
      { date: "2026-12-07", competitionIds: [39], unknownCompetitionIds: [] },
      { date: "2026-12-08", competitionIds: [], unknownCompetitionIds: [140] },
    ],
  };
  assert.equal(scheduleDate(period, null, []), "2026-12-06");
  assert.equal(scheduleDate(period, null, [39]), "2026-12-07"); // 12/6 has no EPL match
  assert.equal(scheduleDate(period, null, [140]), "2026-12-08"); // unconfirmed day stays on the bar
  assert.equal(scheduleDate(period, null, [61]), null);
  assert.equal(scheduleDate(period, "2026-12-03", [78]), "2026-12-03"); // URL date kept as written
  assert.equal(scheduleDate(period, "2026-11-01", []), null); // outside: range notice, never read
  assert.equal(periodKey("2026-12-05", period), "2026-12-05|2026-12-02|2026-12-08");
  assert.equal(periodKey("2026-12-05", undefined), "2026-12-05||");
  same(competitionIds("39,2,39,x,-1"), [39, 2]);
  assert.equal(teamParam("40"), 40);
  assert.equal(teamParam("4.5"), null);
  assert.equal(teamParam(null), null);
});

test("the browser schedule picks the same default date as the server rule", () => {
  const { defaultMatchDate } = loader()("@/features/schedule/useScheduleParams");
  const model = loader()("@/features/schedule/model");
  assert.equal(defaultMatchDate(["2026-12-03", "2026-12-06"], "2026-12-05"), model.defaultMatchDate(["2026-12-03", "2026-12-06"], "2026-12-05"));
});

test("standings URL: same reading on the server and in the browser", () => {
  const { parseStandingsUrl } = loader()("@/features/standings/model");
  const read = (qs) => {
    const params = new URLSearchParams(qs);
    return parseStandingsUrl((key) => params.get(key));
  };
  same(read(""), {
    league: 39, season: null, seasonInvalid: false, stage: "league", stageInvalid: false, type: "goals", typeInvalid: false,
  });
  assert.equal(read("league=99999").league, null);
  assert.equal(read("league=2&stage=r16").stage, "r16");
  assert.equal(read("league=2&stage=xyz").stageInvalid, true);
  assert.equal(read("season=abc").seasonInvalid, true);
  assert.equal(read("type=saves").type, "saves");
  assert.equal(read("type=nope").typeInvalid, true);
});

test("server GET: stored data only, no cookies, no other method, slow answer is 503", async () => {
  const calls = [];
  const fakeFetch = async (url, init) => {
    calls.push({ url, init });
    if (url.includes("slow")) {
      await new Promise((resolve, reject) => init.signal.addEventListener("abort", () => reject(init.signal.reason)));
    }
    return new Response(JSON.stringify({ data: { ok: true }, meta: {} }), { status: 200 });
  };
  const { serverGet, STORED_ONLY_HEADER } = loader({}, { fetch: fakeFetch })("@/lib/api/server-get");
  same(await serverGet("http://backend/api/v1/teams/40", "GET"), { data: { ok: true }, meta: {} });
  const { init } = calls[0];
  assert.equal(init.method, "GET");
  assert.equal(init.headers[STORED_ONLY_HEADER], "1");
  assert.equal(init.credentials, "omit");
  assert.equal(init.cache, "no-store");
  assert.equal(Object.keys(init.headers).some((key) => /cookie|authorization/i.test(key)), false);
  await assert.rejects(serverGet("http://backend/api/v1/me", "POST"), (error) => error.code === "INVALID_REQUEST");
  assert.equal(calls.length, 1, "a non-GET never leaves the server");
});

test("server GET: a timeout or no answer is 503 UPSTREAM_UNAVAILABLE, an error body keeps its code", async () => {
  const offline = loader({}, { fetch: async () => { throw new TypeError("fetch failed"); } })("@/lib/api/server-get");
  await assert.rejects(offline.serverGet("http://backend/api/v1/x", "GET"), (error) => error.status === 503 && error.code === "UPSTREAM_UNAVAILABLE");
  const notFound = loader({}, {
    fetch: async () => new Response(JSON.stringify({ error: { code: "NOT_FOUND", message: "없음" } }), { status: 404 }),
  })("@/lib/api/server-get");
  await assert.rejects(notFound.serverGet("http://backend/api/v1/x", "GET"), (error) => error.status === 404 && error.code === "NOT_FOUND");
  const broken = loader({}, { fetch: async () => new Response("<html>", { status: 200 }) })("@/lib/api/server-get");
  await assert.rejects(broken.serverGet("http://backend/api/v1/x", "GET"), (error) => error.code === "INVALID_RESPONSE");
});

test("server GET: one limit for all of a request's reads, whatever the server's clock does (SEO 1단계, Codex N1)", async () => {
  // `cache` keeps one value per request; outside a server render React does not keep any.
  const perRequest = (fn) => {
    const kept = new Map();
    return (...args) => {
      if (!kept.has(args[0])) kept.set(args[0], fn(...args));
      return kept.get(args[0]);
    };
  };
  let offset = 0;
  class MovedClock extends Date {
    static now() {
      return Date.now() + offset;
    }
  }
  const sent = [];
  const stalled = (url, init) => {
    sent.push(url);
    return new Promise((resolve, reject) => {
      if (init.signal.aborted) reject(init.signal.reason);
      init.signal.addEventListener("abort", () => reject(init.signal.reason));
    });
  };
  const { serverGet, limitServerReads } = loader({ react: { cache: perRequest } }, { fetch: stalled, Date: MovedClock })("@/lib/api/server-get");
  const refused = (error) => error.status === 503 && error.code === "UPSTREAM_UNAVAILABLE";
  const started = performance.now();
  limitServerReads(200);
  offset = -3_600_000;
  await Promise.all(["a", "b"].map((url) => assert.rejects(serverGet(url, "GET"), refused)));
  assert.ok(performance.now() - started < 1_000, "both ended at the one limit");
  await assert.rejects(serverGet("c", "GET"), refused);
  assert.deepEqual(sent, ["a", "b"], "past the limit nothing is sent");
});

test("a failed server read travels as plain status, code and message; answers as they are", async () => {
  const load = loader({ "@tanstack/react-query": loadDependency("@tanstack/query-core") });
  const { serverPrefetch, serverState } = load("@/lib/api/query-client");
  const { ApiError } = load("@/lib/api/errors");
  const client = new QueryClient();
  let attempts = 0;
  await serverPrefetch(client, {
    queryKey: ["broken"],
    queryFn: async () => { attempts++; throw new ApiError(503, "UPSTREAM_UNAVAILABLE", "일시적인 오류"); },
    retry: 3,
  });
  await serverPrefetch(client, { queryKey: ["odd"], queryFn: async () => { throw new Error("secret detail"); } });
  await serverPrefetch(client, { queryKey: ["fine"], queryFn: async () => ({ rows: [1, 2] }) });
  assert.equal(attempts, 1, "no retry while the server renders");
  const state = JSON.parse(JSON.stringify(serverState(client)));
  const byKey = Object.fromEntries(state.queries.map((query) => [query.queryKey[0], query.state]));
  assert.equal(byKey.broken.status, "error");
  same(byKey.broken.error, { status: 503, code: "UPSTREAM_UNAVAILABLE", message: "일시적인 오류" });
  same(byKey.odd.error, { status: 0, code: "INTERNAL_ERROR", message: "일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요." });
  assert.equal(JSON.stringify(state).includes("secret detail"), false, "an unexpected error's text never reaches the page");
  same(byKey.fine.data, { rows: [1, 2] });
  assert.equal(byKey.fine.error, null);
});

test("proxy reading of /page-status: only the backend's own answers count (Codex N2)", () => {
  const { pageVerdict } = loader()("@/lib/page-check");
  assert.equal(pageVerdict(200, { data: { status: "ok" } }), "ok");
  assert.equal(pageVerdict(200, null), "unavailable", "200 with an HTML body");
  assert.equal(pageVerdict(200, { data: {} }), "unavailable");
  assert.equal(pageVerdict(204, null), "unavailable");
  assert.equal(pageVerdict(404, { error: { code: "NOT_FOUND", message: "없음" } }), "not-found");
  assert.equal(pageVerdict(422, { error: { code: "VALIDATION_ERROR" } }), "not-found");
  assert.equal(pageVerdict(404, null), "unavailable", "a 404 page from a server in between");
  assert.equal(pageVerdict(503, { error: { code: "UPSTREAM_UNAVAILABLE" } }), "unavailable");
  assert.equal(pageVerdict(500, null), "unavailable");
});

test("server GET: a body that stops arriving is 503, not an unreadable answer (Codex N3)", async () => {
  const stalled = (status) => async (url, init) => new Response(new ReadableStream({
    start(controller) {
      init.signal.addEventListener("abort", () => controller.error(init.signal.reason));
    },
  }), { status });
  for (const status of [200, 404]) {
    const { serverGet } = loader({}, { fetch: stalled(status) })("@/lib/api/server-get");
    const started = Date.now();
    await assert.rejects(serverGet("http://backend/api/v1/x", "GET"), (error) => error.status === 503 && error.code === "UPSTREAM_UNAVAILABLE", String(status));
    assert.ok(Date.now() - started < 4_000);
  }
  // Cut before the time limit, answers and error answers alike (Codex N3 re-check): a cut 404
  // must never read as "no such page".
  for (const status of [200, 404, 422, 500]) {
    const cut = loader({}, {
      fetch: async () => new Response(new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"error":{"co'));
          controller.error(new TypeError("terminated"));
        },
      }), { status }),
    })("@/lib/api/server-get");
    await assert.rejects(cut.serverGet("http://backend/api/v1/x", "GET"), (error) => error.status === 503 && error.code === "UPSTREAM_UNAVAILABLE", String(status));
  }
});
