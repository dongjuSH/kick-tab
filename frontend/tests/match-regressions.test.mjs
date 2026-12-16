/* Run the real TS/TSX modules with Node's test runner; no browser, network or new dependencies.
 * QueryObserver preserves TanStack's actual cache/structural-sharing behavior. Component
 * hooks are driven explicitly where time and successive query results must be controlled. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryObserver } from "@tanstack/query-core";

const loadDependency = createRequire(import.meta.url);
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
      console, Date, URLSearchParams, ...globals,
    }, { filename: file });
    execute((name) => load(name, path.dirname(file)), loaded, loaded.exports);
    return loaded.exports;
  }
  return load;
}

function hooks() {
  const values = [];
  const dependencies = [];
  let cursor = 0;
  let effects = [];
  const same = (a, b) => a && b && a.length === b.length && a.every((x, i) => Object.is(x, b[i]));
  return {
    react: {
      ...React,
      useId: () => "test-id",
      useRef: (initial) => {
        const index = cursor++;
        return values[index] ??= { current: initial };
      },
      useState: (initial) => {
        const index = cursor++;
        if (!(index in values)) values[index] = initial;
        return [values[index], (value) => { values[index] = value; }];
      },
      useEffect: (effect, deps) => {
        const index = cursor++;
        if (!same(dependencies[index], deps)) {
          dependencies[index] = deps;
          effects.push(effect);
        }
      },
    },
    render(component, props) {
      cursor = 0;
      effects = [];
      const html = renderToStaticMarkup(React.createElement(component, props));
      const cleanups = effects.map((effect) => effect());
      return { html, cleanup: () => cleanups.forEach((cleanup) => cleanup?.()) };
    },
    renderTree(component, props, commit) {
      cursor = 0;
      effects = [];
      const tree = component(props);
      // Host refs are attached during commit, before passive effects. A draft-triggered
      // state update takes effect on the next call, just as on the browser's next render.
      commit(tree);
      effects.forEach((effect) => effect());
    },
  };
}

const team = (id) => ({ id, name: `Team ${id}`, nameKo: `팀 ${id}`, crestUrl: null, detailAvailable: false });
const match = (status = "live") => ({
  id: 123, status, home: team(50), away: team(42),
  competition: { id: 39, nameKo: "프리미어리그" },
  kickoffAt: "2026-11-03T12:00:00Z", kickoffDateKst: "2026-11-03", timeConfirmed: true,
  score: { home: 1, away: 0, penaltyHome: null, penaltyAway: null }, elapsed: 90,
});
const info = (status) => ({ match: match(status), seasonLabel: "2026-27", round: null });
const records = {
  events: { status: "available", data: [] }, statistics: { status: "available", data: [] },
  lineups: { status: "not_yet", data: null }, players: { status: "not_provided", data: null },
};

function reviewReturn({ mine, draft, restricted }) {
  const life = hooks();
  let intent = true;
  const body = { kind: "BODY" };
  let active = body, previous = [], controls = [], fieldRef;
  let renderedText = null;
  const buttons = new Map();
  const focusable = (kind, label) => {
    const node = { kind, label, disabled: false, focus: () => { if (!node.disabled) active = node; } };
    return node;
  };
  const textarea = focusable("TEXTAREA", "평가 수정");
  const area = {
    scrollIntoView() {},
    querySelector(selector) {
      return controls.find((node) => !selector.includes(":not(:disabled)") || !node.disabled);
    },
  };
  const load = loader({
    react: life.react,
    "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: async () => {} }) },
    "next/navigation": { useRouter: () => ({ push() { assert.fail("unexpected navigation"); } }) },
    "@/components/ui/Button": { Button: "button" },
    "@/features/auth/returnTo": {
      hasReviewIntent: () => intent,
      clearReviewIntent: () => { intent = false; },
    },
    "@/features/auth/session": { REVIEW_DRAFT_PREFIX: "kt-review-draft:" },
    "./ReviewTextForm": { ReviewTextForm: "review-form" },
    "./ReviewRestriction": { ReviewRestrictionNotice: () => null, useRestrictionEnd() {} },
  }, { sessionStorage: { getItem: () => draft } });
  const { ReviewComposer } = load("@/features/match/ReviewComposer");
  const props = {
    memberId: "member-a", fixtureId: 1, mine,
    restrictedUntil: restricted ? "2026-12-01T00:00:00Z" : null,
  };
  const commit = (tree) => {
    const nodes = [];
    let nextField;
    tree.props.ref.current = area;
    const visit = (node) => {
      if (Array.isArray(node)) { node.forEach(visit); return; }
      if (!React.isValidElement(node)) return;
      if (node.type === "review-form") {
        nextField = node.props.fieldRef;
        nextField.current = textarea;
        renderedText = node.props.text;
        nodes.push(textarea);
      } else if (node.type === "button") {
        const label = node.props.children;
        if (!buttons.has(label)) buttons.set(label, focusable("BUTTON", label));
        const control = buttons.get(label);
        control.disabled = Boolean(node.props.disabled);
        nodes.push(control);
      }
      visit(node.props.children);
    };
    visit(tree);
    if (fieldRef && !nextField) fieldRef.current = null;
    fieldRef = nextField;
    if (previous.includes(active) && !nodes.includes(active)) active = body;
    previous = nodes;
    controls = nodes.filter((node) => node.kind === "BUTTON");
  };
  // Initial commit, draft restoration commit, and a stable commit afterwards.
  for (let i = 0; i < 3; i++) life.renderTree(ReviewComposer, props, commit);
  return { active, renderedText, intent };
}

for (const [name, options, expectedKind, expectedLabel] of [
  ["a new review", { mine: undefined, draft: null }, "TEXTAREA", undefined],
  ["a kept writing draft", { mine: undefined, draft: "writing draft" }, "TEXTAREA", undefined],
  ["a kept edit draft", { mine: { id: 1, body: "saved" }, draft: "edit draft" }, "TEXTAREA", undefined],
  ["an own review without a draft", { mine: { id: 1, body: "saved" }, draft: null }, "BUTTON", "수정"],
  ["a restricted edit draft", { mine: { id: 1, body: "saved" }, draft: "edit draft", restricted: true }, "BUTTON", "삭제"],
]) {
  test(`review login return focuses ${name} after its controls mount (N11)`, () => {
    const result = reviewReturn(options);
    assert.equal(result.active.kind, expectedKind);
    if (expectedLabel) assert.equal(result.active.label, expectedLabel);
    if (options.draft && !options.restricted) assert.equal(result.renderedText, options.draft);
    assert.equal(result.intent, false);
  });
}
const leaves = {
  "next/link": { __esModule: true, default: ({ children, ...props }) => React.createElement("a", props, children) },
  "@/components/common/TeamCrest": { TeamCrest: () => null, PlayerPhoto: () => null },
};

test("match review composer: hidden '평가 작성'/'평가 수정' label, no '!', restriction keeps its title (2026-11-26)", () => {
  const h = hooks();
  const forms = [];
  const load = loader({ react: h.react,
    "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: async () => {} }) },
    "next/navigation": { useRouter: () => ({ push() {} }) },
    "@/components/ui/Button": { Button: "button" },
    "@/features/auth/returnTo": { hasReviewIntent: () => false, clearReviewIntent() {} },
    "@/features/auth/session": { REVIEW_DRAFT_PREFIX: "kt-review-draft:" },
    "./ReviewTextForm": { ReviewTextForm: (props) => { forms.push(props); return null; } },
    "./ReviewRestriction": { ReviewRestrictionNotice: () => React.createElement("p", null, "제한 안내"), useRestrictionEnd() {} },
  }, { sessionStorage: { getItem: () => null } });
  const { ReviewComposer } = load("@/features/match/ReviewComposer");
  h.render(ReviewComposer, { memberId: "m", fixtureId: 1, mine: undefined, restrictedUntil: null });
  const form = forms.at(-1);
  assert.equal(form.label, "평가 작성");
  assert.equal(form.labelHidden, true);
  assert.equal(renderToStaticMarkup(form.aside), '<span class="ml-auto text-small text-fg-muted">경기당 1개</span>');
  // Restricted with no own review: no field, the visible '평가 작성' title stays.
  const restricted = h.render(ReviewComposer, { memberId: "m", fixtureId: 1, mine: undefined, restrictedUntil: "2026-12-31T00:00:00Z" }).html;
  assert.match(restricted, /<p class="text-label font-bold text-fg">평가 작성<\/p><p>제한 안내<\/p>/);
});

test("records query has no timer of its own: the match update drives it (MAT-004 rule 4, LIVE-004)", () => {
  const load = loader({ "@/lib/api/client": { apiFetch: () => { throw Error("unexpected network"); } } });
  const { matchRecordsQuery } = load("@/features/match/queries");
  for (const status of ["scheduled", "live", "finished"]) {
    const options = matchRecordsQuery(match(status));
    assert.equal(options.refetchInterval, undefined);
    assert.equal(options.refetchOnWindowFocus, false);
  }
});

test("review form label can be kept for screen readers only (match page, user decision 2026-11-26)", () => {
  const h = hooks();
  const { ReviewTextForm } = loader({ ...leaves, react: h.react })("@/features/match/ReviewTextForm");
  const props = { label: "평가 작성", text: "", onChange() {}, pending: false, submitLabel: "등록", onSubmit() {},
    aside: React.createElement("span", null, "경기당 1개") };
  const hidden = h.render(ReviewTextForm, { ...props, labelHidden: true }).html;
  assert.match(hidden, /<label for="[^"]+" class="sr-only">평가 작성<\/label>/);
  assert.match(hidden, /경기당 1개/);
  // My page keeps the visible label ('평가 수정').
  const shown = h.render(ReviewTextForm, { ...props, label: "평가 수정" }).html;
  assert.match(shown, /<label for="[^"]+" class="text-label font-bold text-fg">평가 수정<\/label>/);
});

test("page areas by state: no lineup or review area before kickoff, reviews beside finished records", () => {
  const { areasOf } = loader()("@/features/match/model");
  const of = (status, reviewsAvailable, headToHeadAvailable = false) =>
    areasOf({ ...info(status), reviewsAvailable, headToHeadAvailable });
  assert.deepEqual({ ...of("scheduled", false, true) }, { records: false, headToHead: true, reviews: false, reviewsBeside: false });
  assert.deepEqual({ ...of("live", true) }, { records: true, headToHead: false, reviews: true, reviewsBeside: true });
  assert.deepEqual({ ...of("finished", true) }, { records: true, headToHead: false, reviews: true, reviewsBeside: true });
  // Rulings and stopped matches: the server closes reviews.
  assert.deepEqual({ ...of("finished", false) }, { records: true, headToHead: false, reviews: false, reviewsBeside: false });
  assert.deepEqual({ ...of("abandoned", false) }, { records: true, headToHead: false, reviews: false, reviewsBeside: false });
});

test("timeline records carry an icon kind and text: goal, substitution, cards, cancelled goal (MAT-002)", () => {
  const { eventKind, eventText } = loader()("@/features/match/model");
  const ev = (type, detail, extra = {}) => ({ elapsed: 10, extra: null, side: "home", type, detail, player: "A", assist: null, ...extra });
  const cases = [
    // The team is the timeline column, not part of the text (MAT-002, Figma 52:151).
    [ev("goal", "Normal Goal", { assist: "B" }), "goal", "골 · A (도움 B)"],
    [ev("goal", "Missed Penalty", { assist: "B" }), "missed", "페널티킥 실축 · A"],
    [ev("subst", "Substitution 1", { assist: "B" }), "subst", "교체 · A → B"],
    [ev("card", "Yellow Card", { side: "away" }), "yellow", "경고 · A"],
    [ev("card", "Red Card", { side: "away" }), "red", "퇴장 · A"],
    [ev("card", "Second Yellow card"), "red", "경고 누적 퇴장 · A"],
    [ev("var", "Goal cancelled"), "cancelled", "골 취소 · A"],
    [ev("var", "Penalty confirmed"), "var", "VAR · 페널티킥 인정 · A"],
  ];
  for (const [event, kind, text] of cases) {
    assert.equal(eventKind(event), kind);
    assert.equal(eventText(event), text);
  }
});

test("timeline text splits into kind and people so a long name wraps as a whole (04 4)", () => {
  const { eventParts } = loader()("@/features/match/model");
  const ev = (type, detail, extra = {}) => ({ elapsed: 10, extra: null, side: "home", type, detail, player: "마테이스 더 리흐트", assist: null, ...extra });
  const parts = (event) => JSON.parse(JSON.stringify(eventParts(event)));
  assert.deepEqual(parts(ev("goal", "Normal Goal", { assist: "브루누 페르난드스" })), { kind: "골", people: "마테이스 더 리흐트 (도움 브루누 페르난드스)" });
  assert.deepEqual(parts(ev("subst", "Substitution 1", { assist: "B" })), { kind: "교체", people: "마테이스 더 리흐트 → B" });
  assert.deepEqual(parts(ev("var", "Penalty confirmed")), { kind: "VAR · 페널티킥 인정", people: "마테이스 더 리흐트" });
  assert.deepEqual(parts(ev("card", "Yellow Card", { player: null })), { kind: "경고", people: null });
});

test("timeline keeps a name given without a kind and a kind given without a name (Codex N1)", () => {
  const h = hooks();
  const withEvents = { ...records, events: { status: "available", data: [
    { elapsed: 20, extra: null, side: "home", type: "other", detail: "", player: "브루누 페르난드스", assist: null },
    { elapsed: 30, extra: null, side: "away", type: "card", detail: "Yellow Card", player: null, assist: null },
  ] } };
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: { data: withEvents, meta: { updatedAt: null } }, refetch() {} }) },
    "./queries": { matchRecordsQuery: () => ({}) },
  });
  const { MatchRecords } = load("@/features/match/MatchRecords");
  const { html } = h.render(MatchRecords, { info: info("finished"), tab: "timeline", onTab() {} });
  const visible = html.replace(/<span class="sr-only">[^<]*<\/span>/g, "");
  assert.match(visible, />브루누 페르난드스</);
  assert.match(visible, />경고</);
  assert.doesNotMatch(visible, /inline-block/); // nothing to split in either row
});

test("timeline puts home events left, away right, unknown-team events in the middle (MAT-002)", () => {
  const h = hooks();
  const withEvents = { ...records, events: { status: "available", data: [
    { elapsed: 12, extra: null, side: "home", type: "goal", detail: "Normal Goal", player: "A", assist: null },
    { elapsed: 30, extra: null, side: "away", type: "card", detail: "Yellow Card", player: "Away Player", assist: null },
    { elapsed: 50, extra: null, side: null, type: "card", detail: "Yellow Card", player: "Unknown Player", assist: null },
    { elapsed: 79, extra: null, side: "home", type: "var", detail: "Goal cancelled", player: "A", assist: null },
  ] } };
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: { data: withEvents, meta: { updatedAt: null } }, refetch() {} }) },
    "./queries": { matchRecordsQuery: () => ({}) },
  });
  const { MatchRecords } = load("@/features/match/MatchRecords");
  const { html } = h.render(MatchRecords, { info: info("finished"), tab: "timeline", onTab() {} });
  assert.equal((html.match(/<svg/g) ?? []).length, 3); // sided events only (Figma 52:151)
  // Header: home | 시간 | away.
  assert.match(html, /팀 50[\s\S]*시간[\s\S]*팀 42/);
  const rows = html.match(/<li[\s\S]*?<\/li>/g) ?? [];
  assert.equal(rows.length, 4);
  // Latest first; each sided row: [sr team] [home cell] [minute] [away cell].
  const cells = (row) => row.replace(/^<li[^>]*>/, "").replace(/<\/li>$/, "");
  const minute = (m) => String.raw`<span class="flex min-h-\[52px\] items-center"><span class="[^"]*"><span[^>]*>${m}</span></span></span>`;
  assert.match(rows[0], /79′/);
  assert.match(cells(rows[0]), new RegExp(String.raw`^<span class="sr-only">팀 50, </span><span class="[^"]*justify-end">[\s\S]*골 취소 · <span class="inline-block max-w-full">A</span>[\s\S]*</span>${minute("79′")}<span class="[^"]*"></span>$`));
  // Figma 52:151: only '50′ / 소속 미확인' on the line; the event itself is read out only.
  assert.match(rows[1], /<span class="sr-only">소속 미확인, 경고 · Unknown Player, <\/span>/);
  const visible = rows[1].replace(/<span class="sr-only">[^<]*<\/span>/, "");
  assert.match(visible, /50′[\s\S]*소속 미확인/);
  assert.doesNotMatch(visible, /Unknown Player|<svg/);
  assert.match(cells(rows[2]), new RegExp(String.raw`^<span class="sr-only">팀 42, </span><span class="[^"]*justify-end"></span>${minute("30′")}<span class="[^"]*">[\s\S]*경고 · <span class="inline-block max-w-full">Away Player</span>`));
  assert.doesNotMatch(html, /데이터 제공사가 전달한 이벤트만/);
});

test("a live match in a break reads 하프타임 / 연장 전 휴식, without a minute", () => {
  const h = hooks();
  const load = loader({ ...leaves, react: h.react });
  const { MatchStatusBadge } = load("@/components/common/MatchStatusBadge");
  const badge = (liveBreak, elapsed) =>
    h.render(MatchStatusBadge, { match: { ...match("live"), elapsed, liveBreak } }).html.replace(/<[^>]+>/g, "");
  assert.equal(badge(null, 63), "진행 중 63′");
  assert.equal(badge("half_time", 45), "하프타임");
  assert.equal(badge("extra_time", 90), "연장 전 휴식");
});

test("timeline period rows: status on top, half time and full time on the line (Figma 161:4161)", () => {
  const { timelineRows } = loader()("@/features/match/model");
  const ev = (elapsed, extra = null) => ({ elapsed, extra, side: "home", type: "goal", detail: "Normal Goal", player: "A", assist: null });
  const show = (events, statusCode, elapsed) =>
    Array.from(timelineRows(events, { statusCode, match: { elapsed } }), (row) =>
      row.kind === "period" ? `${row.minute} ${row.label}` : `${row.event.elapsed}${row.event.extra ? `+${row.event.extra}` : ""}`);
  // Live in the second half: status minute on top, '전반 종료' between the halves.
  assert.deepEqual(show([ev(12), ev(45, 2), ev(61)], "2H", 63), ["63′ 후반 진행 중", "61", "45′ 전반 종료", "45+2", "12"]);
  // Live in the first half: no half-time row yet; a later stoppage event sets the minute.
  assert.deepEqual(show([ev(12), ev(45, 2)], "1H", 45), ["45+2′ 전반 진행 중", "45+2", "12"]);
  assert.deepEqual(show([ev(12)], "HT", 45), ["45′ 전반 종료", "12"]);
  // Second half not started by any event yet: '전반 종료' sits on top of the first-half events.
  assert.deepEqual(show([ev(7), ev(44)], "2H", 50), ["50′ 후반 진행 중", "45′ 전반 종료", "44", "7"]);
  // Finished (no stoppage minutes from the provider).
  assert.deepEqual(show([ev(16), ev(57), ev(90, 3)], "FT", 90), ["90+3′ 경기 종료", "90+3", "57", "45′ 전반 종료", "16"]);
  // Extra time: '후반 종료' before the extra-time events.
  assert.deepEqual(show([ev(30), ev(88), ev(105)], "AET", 120), ["120′ 경기 종료", "105", "90′ 후반 종료", "88", "45′ 전반 종료", "30"]);
  // No event yet: the period rows still show.
  assert.deepEqual(show([], "HT", 45), ["45′ 전반 종료"]);
  assert.deepEqual(show([], "2H", 50), ["50′ 후반 진행 중", "45′ 전반 종료"]);
  // Half-time substitutions (45′, no stoppage, after every first-half event) sit above '전반 종료'.
  const sub = (elapsed, extra = null) => ({ ...ev(elapsed, extra), type: "subst", detail: "Substitution 1" });
  const kinds = (events, statusCode, elapsed) =>
    Array.from(timelineRows(events, { statusCode, match: { elapsed } }), (row) =>
      row.kind === "period" ? row.label : `${row.event.type} ${row.event.elapsed}${row.event.extra ? `+${row.event.extra}` : ""}`);
  assert.deepEqual(kinds([ev(30), sub(45), sub(45), ev(52)], "2H", 60),
    ["후반 진행 중", "goal 52", "subst 45", "subst 45", "전반 종료", "goal 30"]);
  assert.deepEqual(kinds([ev(30), sub(45)], "HT", 45), ["subst 45", "전반 종료", "goal 30"]);
  // A 45′ substitution followed by a first-half stoppage event was made in the first half.
  assert.deepEqual(kinds([sub(45), ev(45, 2)], "2H", 50), ["후반 진행 중", "전반 종료", "goal 45+2", "subst 45"]);
  // A stoppage-time substitution (45+1′) is a first-half event.
  assert.deepEqual(kinds([sub(45, 1)], "2H", 50), ["후반 진행 중", "전반 종료", "subst 45+1"]);
  // Before half time a 45′ substitution stays where it is.
  assert.deepEqual(kinds([sub(45)], "1H", 45), ["전반 진행 중", "subst 45"]);
  // The API sends no minute for a finished match: the regular end minute.
  assert.deepEqual(show([ev(7), ev(57)], "FT", null), ["90′ 경기 종료", "57", "45′ 전반 종료", "7"]);
  assert.deepEqual(show([ev(100)], "PEN", null), ["120′ 경기 종료", "100", "90′ 후반 종료", "45′ 전반 종료"]);
  // Unknown or ruling codes: events only.
  assert.deepEqual(show([ev(30)], "AWD", null), ["30"]);
});

test("without a lineup the lineup tab keeps the ratings by team, missing as a dash (04 7)", () => {
  const h = hooks();
  const players = [
    { playerId: 1, name: "Home Best", photoUrl: null, side: "home", rating: 8.4 },
    { playerId: 2, name: "Away Best", photoUrl: null, side: "away", rating: 8.1 },
    { playerId: 3, name: "Home Unrated", photoUrl: null, side: "home", rating: null },
  ];
  const withRatings = { ...records, players: { status: "available", data: players } };
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: { data: withRatings, meta: { updatedAt: null } }, refetch() {} }) },
    "./queries": { matchRecordsQuery: () => ({}) },
  });
  const { MatchRecords } = load("@/features/match/MatchRecords");
  // The ratings tab is gone (three tabs): ratings show in the lineup tab, under its state.
  const { html } = h.render(MatchRecords, { info: info("finished"), tab: "lineups", onTab() {} });
  assert.deepEqual([...html.matchAll(/role="tab"[^>]*>([^<]+)</g)].map((m) => m[1]), ["라인업", "타임라인", "팀 통계"]);
  assert.match(html, /공식 라인업을 기다리고 있습니다/);
  const cards = html.match(/<section class="flex min-w-0 flex-col rounded-control[\s\S]*?<\/section>/g) ?? [];
  assert.equal(cards.length, 2);
  assert.match(cards[0], /팀 50[\s\S]*Home Best[\s\S]*8\.4[\s\S]*Home Unrated[\s\S]*—/);
  assert.match(cards[1], /팀 42[\s\S]*Away Best[\s\S]*8\.1/);
  assert.doesNotMatch(cards[1], /Home/);
  assert.match(html, /미제공 평점은 —로 표시합니다/);
  assert.doesNotMatch(html, /<table/);
});

test("recent form uses the shared row: oldest first, home and away sides from the venue (MAT-005)", () => {
  const { formItems } = loader()("@/features/match/model");
  const items = formItems("도르트문트", [
    { kickoffDateKst: "2026-11-08", competition: "분데스리가", opponentName: "바이에른", venue: "away", goalsFor: 0, goalsAgainst: 3, result: "L" },
    { kickoffDateKst: "2026-11-01", competition: "DFB 포칼", opponentName: "라이프치히", venue: "home", goalsFor: 2, goalsAgainst: null, result: "W" },
  ]);
  assert.equal(
    JSON.stringify(items.map((i) => [i.date, i.competition, i.home, i.goalsHome, i.goalsAway, i.away, i.result])),
    JSON.stringify([
      ["2026-11-01", "DFB 포칼", "도르트문트", 2, null, "라이프치히", "W"],
      ["2026-11-08", "분데스리가", "바이에른", 3, 0, "도르트문트", "L"],
    ]),
  );
});

test("match reviews show the count only: no star rating or average", () => {
  const h = hooks();
  const list = { summary: { count: 2 }, items: [
    { id: 1, authorNickname: null, body: "좋은 경기", likes: 3, dislikes: 1, createdAt: "", updatedAt: "" },
    { id: 2, authorNickname: "축구좋아", body: "후반 집중력", likes: 0, dislikes: 0, createdAt: "", updatedAt: "" },
  ] };
  const reviewLoader = (data, react = h.react) => loader({ ...leaves, react,
    "@tanstack/react-query": { useQuery: (o) => (o.reviews ? { data, isPending: false } : {}), useQueryClient: () => ({}) },
    "next/navigation": { useRouter: () => ({ push() {} }) },
    "@/features/auth/session": { useAuth: () => ({ status: "guest" }) },
    "./queries": { reviewsQuery: () => ({ reviews: true }), matchInfoQuery: () => ({}) },
  }, { URL })("@/features/match/ReviewSection");
  const { html } = h.render(reviewLoader(list).ReviewSection, { fixtureId: 1, sort: "popular", onSort() {} });
  assert.match(html, /경기 평가/);
  // Guest notice as the latest Figma (408:16478): primary 로그인 → the login that returns to
  // this match's review area (02, AUTH-005).
  assert.match(html, /로그인 후 경기 평가를 작성할 수 있습니다\./);
  const login = html.match(/<a [^>]*>로그인<\/a>/)?.[0] ?? "";
  assert.match(login, /bg-action/);
  assert.match(login, /href="\/login\?returnTo=%2Fmatches%2F1&amp;intent=review%3A1"/);
  assert.match(html, /2건/);
  assert.match(html, /좋아요 3/);
  assert.match(html, /인기순/);
  assert.doesNotMatch(html, /평점|평균|★/);
  // Fresh hook slots: the list items (reactions) changed the hook order of the first render.
  const h2 = hooks();
  const none = h2.render(reviewLoader({ summary: { count: 0 }, items: [] }, h2.react).ReviewSection,
    { fixtureId: 1, sort: "latest", onSort() {} }).html;
  assert.match(none, /아직 평가가 없습니다/);
  assert.match(none, /평가 0건/);
});

/** The composer with a real storage and a scripted server; `form()` is the field's last props. */
function composer({ mine, answers = [], onSavedNote }) {
  const h = hooks();
  const stored = new Map();
  const forms = [];
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQueryClient: () => ({ invalidateQueries: async () => {} }) },
    "next/navigation": { useRouter: () => ({ push() {} }) },
    "@/features/auth/returnTo": { hasReviewIntent: () => false, clearReviewIntent() {} },
    "@/features/auth/session": { REVIEW_DRAFT_PREFIX: "kt-review-draft:", memberRequest: (send) => send(), checkSession: async () => "member" },
    "@/lib/api/client": { apiFetch: async () => { const next = answers.shift(); if (next.name === "ApiError") throw next; return { data: next }; } },
    "./ReviewTextForm": { ReviewTextForm: (props) => { forms.push(props); return null; } },
  }, { DOMException, sessionStorage: {
    getItem: (key) => stored.get(key) ?? null,
    setItem: (key, value) => stored.set(key, value),
    removeItem: (key) => stored.delete(key),
  } });
  const { ApiError } = load("@/lib/api/errors");
  const { ReviewComposer } = load("@/features/match/ReviewComposer");
  const render = (props = {}) =>
    h.render(ReviewComposer, { memberId: "m", fixtureId: 1, mine, restrictedUntil: null, onSavedNote, ...props }).html;
  return { ApiError, answers, stored, render, form: () => { render(); return forms.at(-1); } };
}

test("a refused review stays in the field and in no storage until a save goes through", async () => {
  const c = composer({ onSavedNote() {} });
  c.answers.push(new c.ApiError(422, "REVIEW_BLOCKED", "저장할 수 없습니다."));
  c.form().onChange("막힌 글");
  assert.deepEqual([...c.stored.values()], ["막힌 글"]);
  await c.form().onSubmit();
  assert.equal(c.form().text, "막힌 글");
  assert.equal(c.form().error, "저장할 수 없습니다.");
  assert.equal(c.stored.size, 0);
  c.form().onChange("막힌 글을 고치는 중");
  assert.equal(c.stored.size, 0); // still the refused text until something is saved
  c.answers.push({ id: 9, holdReason: null });
  await c.form().onSubmit();
  c.form().onChange("다음 글");
  assert.deepEqual([...c.stored.values()], ["다음 글"]);
});

test("a review kept for checking says so to its author only", async () => {
  const notes = [];
  const c = composer({ onSavedNote: (note) => notes.push(note), answers: [{ id: 9, holdReason: "외부 링크 확인 필요" }] });
  c.form().onChange("링크");
  await c.form().onSubmit();
  assert.match(notes[0], /^평가를 저장했습니다\. 운영자 확인이 필요한/);
  const held = composer({ mine: { id: 9, body: "링크", holdReason: "외부 링크 확인 필요" } });
  const html = held.render();
  assert.match(html, /검토 중/);
  assert.match(html, /다른 이용자에게 보이지 않습니다/);
  assert.match(html, /사유: 외부 링크 확인 필요\./);
  assert.match(held.render({ savedNote: notes[0] }), /평가를 저장했습니다/);
  // Closing: no date, no edit; deleting one's own review stays.
  const closing = held.render({ restrictedUntil: "closing" });
  assert.match(closing, /계정 해지를 예고해/);
  assert.match(closing, /<button[^>]*disabled=""[^>]*>수정/);
  assert.doesNotMatch(closing, /<button[^>]*disabled=""[^>]*>삭제/);
  assert.match(held.render({ restrictedUntil: "refused" }), /바뀐 이용약관에 동의하지 않아/);
  // Hidden for a rights request: fixing the text is not offered as the way out.
  const asked = composer({ mine: { id: 9, body: "글", holdReason: "권리 침해 요청 확인 필요", holdByRequest: true } });
  assert.match(asked.render({ savedNote: notes[0] }), /고쳐도 운영자가 결정할 때까지 공개되지 않습니다/);
  assert.doesNotMatch(asked.render(), /바로 공개됩니다/);
  assert.doesNotMatch(composer({ mine: { id: 9, body: "좋은 경기", holdReason: null } }).render(), /검토 중/);
});

test("only the operator gets a delete button, never on an own review; a hidden review is the author's", () => {
  const item = (id, extra) => ({ id, version: 1, authorNickname: `회원${id}`, body: `평가 ${id}`, likes: 0, dislikes: 0, mine: false, myReaction: null, holdReason: null, ...extra });
  const render = (member, list) => {
    const h = hooks();
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": {
        queryOptions: (o) => o,
        useQuery: (o) => (o.queryKey[1] === "info" ? { data: o.enabled ? { data: { match: match("finished") } } : undefined } : { data: list, isPending: false }),
        useQueryClient: () => ({}),
      },
      "next/navigation": { useRouter: () => ({ push() {} }) },
      "@/features/auth/session": { useAuth: () => ({ status: "member", member: { id: "m", ...member } }), REVIEW_DRAFT_PREFIX: "x" },
      "./ReviewComposer": { ReviewComposer: ({ mine }) => React.createElement("i", null, `내 글 ${mine?.id ?? "없음"}`) },
    }, { URL });
    const { ReviewSection } = load("@/features/match/ReviewSection");
    return h.render(ReviewSection, { fixtureId: 1, sort: "popular", onSort() {} }).html;
  };
  const list = { summary: { count: 2 }, items: [item(1, { mine: true }), item(2)], held: null };
  const admin = render({ isAdmin: true }, list);
  assert.deepEqual([...admin.matchAll(/aria-label="([^"]*평가 삭제)"/g)].map((m) => m[1]), ["회원2 평가 삭제"]);
  assert.doesNotMatch(render({ isAdmin: false }, list), /평가 삭제/);
  const held = render({ isAdmin: false }, { summary: { count: 1 }, items: [item(2)], held: item(7, { mine: true, holdReason: "외부 링크 확인 필요" }) });
  assert.match(held, /내 글 7/);
  assert.doesNotMatch(held, /평가 7/); // not in the public list
  assert.doesNotMatch(held, /권리 침해/);
  const asked = render({ isAdmin: false }, { summary: { count: 1, byRequest: 2 }, items: [item(2)], held: null });
  assert.match(asked, /권리 침해 요청에 따라 조치한 평가가 2건 있습니다\./);
});

test("the next member on this tab never gets the hidden review of the one before", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  let auth = { status: "loading" };
  let changed = () => {};
  const effects = [];
  const load = loader({
    "@tanstack/react-query": { queryOptions: (o) => o, useQueryClient: () => client },
    "@/lib/api/client": { apiFetch: async () => ({ data: { items: [], held: { id: 7, body: "A의 숨긴 글" } } }) },
    react: { ...React, useEffect: (effect) => effects.push(effect) },
    "./session": { readAuth: () => auth, subscribeAuth: (listener) => { changed = listener; return () => {}; }, checkSession: async () => "member" },
  });
  const { reviewsQuery } = load("@/features/match/queries");
  load("@/features/auth/AuthSync").AuthSync();
  effects.forEach((effect) => effect());
  // Nothing is asked before it is known who looks.
  assert.equal(reviewsQuery(1, "popular", null).enabled, false);
  auth = { status: "member", member: { id: "a" } };
  changed();
  const query = (viewer) => client.getQueryCache().find({ queryKey: reviewsQuery(1, "popular", viewer).queryKey });
  const observer = new QueryObserver(client, reviewsQuery(1, "popular", "a"));
  const stop = observer.subscribe(() => {});
  await client.fetchQuery(reviewsQuery(1, "popular", "a"));
  assert.equal(observer.getCurrentResult().data.held.body, "A의 숨긴 글");
  auth = { status: "member", member: { id: "b" } };
  changed();
  assert.equal(query("a"), undefined);
  observer.setOptions(reviewsQuery(1, "popular", "b")); // the next render of the section
  assert.equal(observer.getCurrentResult().data, undefined);
  stop();
  client.clear();
});

test("team crest and name are one link only for team-browse teams", () => {
  const h = hooks();
  const { Scoreboard } = loader({ ...leaves, react: h.react })("@/features/match/Scoreboard");
  const base = info("finished");
  const props = { info: { ...base, match: { ...base.match, home: { ...team(50), detailAvailable: true } } },
    updatedAt: null, checkedAt: 0, heading: "경기" };
  const { html } = h.render(Scoreboard, props);
  const links = html.match(/<a [^>]*>[\s\S]*?<\/a>/g) ?? [];
  assert.equal(links.length, 1);
  assert.match(links[0], /href="\/teams\/50"/);
  assert.match(links[0], /팀 50/);
  assert.doesNotMatch(html, /teams\/42/);
  assert.match(html, /팀 42/);
  assert.doesNotMatch(html, /팀 상세 미제공/);
});

test("live to finished fetches final records once and keeps cached records on failure", () => {
  const h = hooks();
  let calls = 0;
  const options = [];
  const result = { data: { data: records, meta: { updatedAt: null } }, isError: false,
    refetch: (o) => { calls++; options.push(o); } };
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => result },
    "./queries": { matchRecordsQuery: () => ({}) },
  });
  const { MatchRecords } = load("@/features/match/MatchRecords");
  const props = { info: info("live"), infoUpdatedAt: 1, tab: "timeline", onTab() {} };
  h.render(MatchRecords, props);
  assert.equal(calls, 0);
  // Each live match update reads the record once, joining a read already running.
  props.infoUpdatedAt = 2;
  h.render(MatchRecords, props);
  assert.equal(calls, 1);
  assert.deepEqual({ ...options[0] }, { cancelRefetch: false });
  h.render(MatchRecords, props);
  assert.equal(calls, 1);
  // The update that brings the finish reads the final record exactly once (Codex 2026-11-11).
  props.info = info("finished");
  props.infoUpdatedAt = 3;
  h.render(MatchRecords, props);
  assert.equal(calls, 2);
  assert.equal(options[1], undefined);
  // A finished match is not re-read by later match updates.
  props.infoUpdatedAt = 4;
  h.render(MatchRecords, props);
  assert.equal(calls, 2);
  result.isError = true;
  const { html } = h.render(MatchRecords, props);
  assert.equal(calls, 2);
  assert.match(html, /최신 기록으로 갱신하지 못했습니다/);
  assert.match(html, /아직 기록된 이벤트가 없습니다/);
});

test("abandoned match exposes timeline only even if URL selects another tab", () => {
  const h = hooks();
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: { data: records, meta: { updatedAt: null } }, refetch() {} }) },
    "./queries": { matchRecordsQuery: () => ({}) },
  });
  const { MatchRecords } = load("@/features/match/MatchRecords");
  const { html } = h.render(MatchRecords, { info: info("abandoned"), tab: "ratings", onTab() {} });
  assert.match(html, /타임라인/);
  assert.doesNotMatch(html, /role="tab"|팀 통계|선수 평점/);
});

test("live staleness warning advances with time while cached query timestamp is unchanged", () => {
  const h = hooks();
  const time = Date.now();
  let tick;
  let removed = 0;
  const load = loader({ ...leaves, react: h.react }, {
    Date: class extends Date { static now() { return time + 181_000; } },
    document: { visibilityState: "visible", addEventListener() {}, removeEventListener() { removed++; } },
    window: { setInterval(fn) { tick = fn; return 1; }, clearInterval() { removed++; }, addEventListener() {}, removeEventListener() { removed++; } },
  });
  const { Scoreboard } = load("@/features/match/Scoreboard");
  const props = { info: info("live"), updatedAt: new Date(time).toISOString(), checkedAt: time, heading: "경기" };
  const initial = h.render(Scoreboard, props);
  assert.doesNotMatch(initial.html, /갱신이 지연/);
  tick();
  assert.match(h.render(Scoreboard, props).html, /갱신이 지연/);
  initial.cleanup();
  assert.equal(removed, 3);
});

test("HTTP 200 unavailable H2H and both team forms have retry buttons", () => {
  const h = hooks();
  const unavailable = { status: "unavailable", data: null };
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: { data: {
      meetings: unavailable, homeForm: unavailable, awayForm: unavailable,
    } }, refetch() {} }) },
    "./queries": { headToHeadQuery: () => ({}) },
    "./PrematchLineup": { PrematchLineup: () => null },
  });
  const { HeadToHeadSection } = load("@/features/match/HeadToHeadSection");
  const { html } = h.render(HeadToHeadSection, { info: info("scheduled") });
  assert.equal((html.match(/다시 확인<\/button>/g) ?? []).length, 3);
  assert.match(html, /상대 전적을 불러오지 못했습니다/);
});

test("head-to-head rows read 'home score away' from this match's home side, chips below (Figma 63:1909)", () => {
  const h = hooks();
  const meeting = (homeIsCurrentHome, scoreHome, scoreAway, extra = {}) => ({
    kickoffDateKst: "2026-04-12", competition: "프리미어리그", homeIsCurrentHome,
    scoreHome, scoreAway, penaltyHome: null, penaltyAway: null, ...extra,
  });
  const form = { status: "available", data: [] };
  const render = (meetings) => {
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": { useQuery: () => ({ data: { data: { meetings, homeForm: form, awayForm: form } }, refetch() {} }) },
      "./queries": { headToHeadQuery: () => ({}) },
    "./PrematchLineup": { PrematchLineup: () => null },
    });
    const { HeadToHeadSection } = load("@/features/match/HeadToHeadSection");
    return h.render(HeadToHeadSection, { info: info("scheduled") }).html;
  };
  const html = render({ status: "available", summary: { homeWins: 1, draws: 1, awayWins: 0 }, data: [
    meeting(true, 2, 1),
    meeting(false, 3, 1),  // played at the other ground: turned to this match's home side
    meeting(true, 1, 1, { penaltyHome: 4, penaltyAway: 3 }),
  ] });
  const text = html.replace(/<[^>]+>/g, "|");
  assert.match(text, /팀 50 2 : 1 팀 42/);
  assert.match(text, /팀 50 1 : 3 팀 42/);
  assert.match(text, /팀 50 1 : 1 \(PK 4:3\) 팀 42/);
  assert.doesNotMatch(text, /\|홈\||\|원정\|/);  // no venue line under the date
  assert.match(html, /<caption[^>]*>최근 공식 맞대결, 스코어는 팀 50 기준<\/caption>/);
  // Win/draw/win chips come after the table.
  assert.ok(html.indexOf("맞대결 요약") > html.indexOf("</table>"));
  assert.match(text, /팀 50 1승[\s\S]*1무[\s\S]*팀 42 0승/);
  const none = render({ status: "available", summary: null, data: [] });
  assert.match(none, /맞대결 기록이 없습니다/);
  assert.doesNotMatch(none, /맞대결 요약|<table/);
});

test("unchanged version checks retry a failed TOP5 replacement with TanStack structural sharing", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  const h = hooks();
  let fail = true;
  let calls = 0;
  const old = { version: 1, currentWeek: { start: "2026-11-02" }, view: "delayed",
    week: { start: "2026-11-02", end: "2026-11-08" }, items: [] };
  const fresh = { ...old, version: 2 };
  const currentOptions = { queryKey: ["top-matches", "current"], queryFn: async () => {
    calls++;
    if (fail) throw Error("mock failure");
    return fresh;
  }, staleTime: Infinity };
  client.setQueryData(currentOptions.queryKey, old);
  const observer = new QueryObserver(client, currentOptions);
  const unsubscribe = observer.subscribe(() => {});
  const versionKey = ["top-matches", "version"];
  const version = { version: 2, currentWeekStart: "2026-11-02" };
  client.setQueryData(versionKey, version, { updatedAt: 1 });
  const shared = client.getQueryData(versionKey);
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": {
      useQueryClient: () => client,
      useQuery: (options) => options === currentOptions
        ? { ...observer.getCurrentResult(), refetch: () => observer.refetch() }
        : { data: client.getQueryData(versionKey), dataUpdatedAt: client.getQueryState(versionKey).dataUpdatedAt },
    },
    "next/navigation": { usePathname: () => "/" },
    "@/lib/hooks/useMediaQuery": { DESKTOP_QUERY: "", useMediaQuery: () => true },
    "@/components/ui/Dialog": { BottomSheet: () => null },
    "./Top5List": { Top5List: () => null },
    "./queries": { currentTopMatchesQuery: currentOptions, topMatchesVersionQuery: {},
      isOutdated: (data, latest) => data.version !== latest.version },
  });
  try {
    const { Top5Strip } = load("@/features/top5/Top5Strip");
    h.render(Top5Strip, {});
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(calls, 1);
    assert.equal(client.getQueryData(currentOptions.queryKey).version, 1);
    fail = false;
    client.setQueryData(versionKey, { ...version }, { updatedAt: 2 });
    assert.equal(client.getQueryData(versionKey), shared);
    h.render(Top5Strip, {});
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(calls, 2);
    assert.equal(client.getQueryData(currentOptions.queryKey).version, 2);
  } finally {
    unsubscribe();
    client.clear();
  }
});

test("after kickoff a still-scheduled match reads 상태 확인 중, never 예정 (03 guest UX 2026-11-09)", () => {
  const { awaitingStatus } = loader()("@/lib/format/match");
  const kickoff = Date.parse("2026-11-10T18:00:00Z");
  const match = { status: "scheduled", timeConfirmed: true, kickoffAt: "2026-11-10T18:00:00Z" };
  assert.equal(awaitingStatus(match, kickoff - 60_000), false);
  assert.equal(awaitingStatus(match, kickoff + 60_000), true);
  // The server render passes 0 (no clock), and an unfixed time or a started match never waits.
  assert.equal(awaitingStatus(match, 0), false);
  assert.equal(awaitingStatus({ ...match, timeConfirmed: false }, kickoff + 60_000), false);
  assert.equal(awaitingStatus({ ...match, status: "live" }, kickoff + 60_000), false);
});

test("main team view starts at every competition and clearing restores the earlier date and competitions (SCH-006, 2026-11-10)", () => {
  const { withTeam, withoutTeam } = loader()("@/features/schedule/useScheduleParams");
  const decode = (q) => Object.fromEntries(new URLSearchParams(q));
  // Date view with Serie A on 11/14 → pick a team: every competition, return point saved.
  const picked = withTeam("date=2026-11-14&competitions=135", 50);
  assert.deepEqual(decode(picked), { date: "2026-11-14", team: "50", from: "135" });
  // Narrowing the team view and switching teams keep the return point; a new team starts at all.
  const narrowed = new URLSearchParams(picked); narrowed.set("competitions", "39");
  assert.deepEqual(decode(withTeam(narrowed.toString(), 42)), { date: "2026-11-14", team: "42", from: "135" });
  // Clearing restores date and competitions.
  assert.deepEqual(decode(withoutTeam(narrowed.toString())), { date: "2026-11-14", competitions: "135" });
  // From "every competition" (no competitions param) the restore is every competition again.
  const fromAll = withTeam("date=2026-11-12", 50);
  assert.equal(new URLSearchParams(fromAll).get("from"), "all");
  assert.deepEqual(decode(withoutTeam(fromAll)), { date: "2026-11-12" });
  // A shared team link without a return point clears to every competition.
  assert.deepEqual(decode(withoutTeam("team=50&competitions=39")), {});
});

test("applying competitions skips unconfirmed dates and moves to the nearest confirmed match day (SCH-004, Figma 308:4631)", () => {
  const { nearestMatchDate } = loader()("@/features/schedule/useScheduleParams");
  const dates = ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"];
  const states = { "2026-11-09": "ready", "2026-11-10": "empty", "2026-11-11": "unknown", "2026-11-12": "ready", "2026-11-13": "ready" };
  const stateOf = (d) => states[d];
  // Codex case: today 11/10 confirmed empty, 11/11 unconfirmed, 11/12 has matches → 11/12.
  assert.equal(nearestMatchDate(dates, "2026-11-10", "2026-11-10", stateOf), "2026-11-12");
  // A date with matches (or an unconfirmed one) stays; past dates are never chosen.
  assert.equal(nearestMatchDate(dates, "2026-11-10", "2026-11-12", stateOf), undefined);
  assert.equal(nearestMatchDate(dates, "2026-11-10", "2026-11-11", stateOf), undefined);
  // Before the availability arrives nothing moves.
  assert.equal(nearestMatchDate(dates, "2026-11-10", "2026-11-10", (d) => (d === "2026-11-10" ? "empty" : "pending")), undefined);
});

test("default match day: today when it has a match, else the nearest later one, else none (SCH-002, 2026-11-19)", () => {
  const { defaultMatchDate } = loader()("@/features/schedule/useScheduleParams");
  const dates = ["2026-11-13", "2026-11-14", "2026-11-15", "2026-11-19", "2026-11-20"];
  assert.equal(defaultMatchDate(dates, "2026-11-19"), "2026-11-19");
  // No match today (11/17): the next match day, never a past one.
  assert.equal(defaultMatchDate(dates, "2026-11-17"), "2026-11-19");
  // Nothing ahead: no default ("예정 일정 없음" with the past days still on the bar).
  assert.equal(defaultMatchDate(dates, "2026-11-21"), null);
  assert.equal(defaultMatchDate([], "2026-11-19"), null);
});

test("KST date turns at 15:00 UTC", () => {
  const { kstTodayIso } = loader()("@/lib/format/kst");
  assert.equal(kstTodayIso(new Date("2026-11-18T14:59:59Z")), "2026-11-18");
  assert.equal(kstTodayIso(new Date("2026-11-18T15:00:00Z")), "2026-11-19");
  assert.equal(kstTodayIso(new Date("2026-12-31T15:00:00Z")), "2027-01-01");
});

test("match card: HH:mm or 시간 미정, and VS only between the teams of a scheduled match (2026-11-19)", () => {
  const { kickoffTime, scoreText } = loader()("@/lib/format/match");
  const base = { kickoffAt: "2026-11-19T11:30:00Z", timeConfirmed: true, status: "scheduled",
    score: { home: null, away: null } };
  assert.equal(kickoffTime(base), "20:30");
  assert.equal(kickoffTime({ ...base, kickoffAt: "2026-11-18T15:05:00Z" }), "00:05");
  assert.equal(kickoffTime({ ...base, timeConfirmed: false }), "시간 미정");
  assert.equal(scoreText(base), "VS");
  assert.equal(scoreText({ ...base, status: "postponed" }), "—");
  assert.equal(scoreText({ ...base, status: "live", score: { home: 1, away: 0 } }), "1 : 0");
  assert.equal(scoreText({ ...base, status: "finished", score: { home: 2, away: 2 } }), "2 : 2");
  assert.equal(scoreText({ ...base, status: "finished" }), "—");
});

test("a vanished date announces the new target again when Back restores different competitions (N12)", () => {
  const values = [];
  let cursor = 0;
  let dirty = false;
  let effects = [];
  const react = {
    ...React,
    useState(initial) {
      const index = cursor++;
      if (!(index in values)) values[index] = typeof initial === "function" ? initial() : initial;
      return [values[index], (value) => {
        const next = typeof value === "function" ? value(values[index]) : value;
        if (!Object.is(next, values[index])) { values[index] = next; dirty = true; }
      }];
    },
    useEffect(effect) { effects.push(effect); },
  };
  let date = "2026-11-21";
  let competitions = [78];
  let period = {
    today: "2026-11-19", start: "2026-11-21", end: "2026-11-23",
    dates: [
      { date: "2026-11-21", competitionIds: [39, 78], unknownCompetitionIds: [] },
      { date: "2026-11-22", competitionIds: [39], unknownCompetitionIds: [] },
      { date: "2026-11-23", competitionIds: [78], unknownCompetitionIds: [] },
    ],
  };
  const update = (change) => { date = change.date; dirty = true; };
  const pending = { isPending: true, isError: false };
  const success = (data) => ({ data, isPending: false, isError: false, isSuccess: true, refetch() {} });
  const emptyList = { data: [], meta: { failedCompetitionIds: [], updatedAt: null } };
  const { ScheduleSection } = loader({
    react,
    "@tanstack/react-query": { useQuery: (options) => {
      if (options.queryKey[0] === "availability") return success(period);
      if (options.queryKey[0] === "date") return success(emptyList);
      return pending;
    } },
    "@/lib/hooks/useHydrated": { useHydrated: () => true },
    "@/features/favorites/useFavorites": { useFavorites: () => ({ status: "ready", ids: [] }) },
    "@/components/common/CompetitionFilter": { CompetitionFilter: () => null },
    "@/components/common/MatchCard": { MatchCard: () => null },
    "@/components/common/TeamSearch": { TeamSearch: () => null },
    "@/components/ui/Button": { Button: ({ children }) => React.createElement("button", null, children) },
    "@/features/favorites/FavoriteTeamButtons": { FavoriteTeamButtons: () => null },
    "./DateBar": { DateBar: () => null },
    "./queries": {
      competitionsQuery: { queryKey: ["competitions"] },
      fixtureAvailabilityQuery: () => ({ queryKey: ["availability"] }),
      fixturesByDateQuery: (day) => ({ queryKey: ["date", day] }),
      teamScheduleQuery: () => ({ queryKey: ["team"] }),
      favoriteScheduleQuery: () => ({ queryKey: ["favorites"] }),
    },
    "./useScheduleParams": {
      defaultMatchDate: (dates, today) => dates.find((day) => day >= today) ?? null,
      useScheduleParams: () => ({ today: period.today, date, competitions, team: null, update }),
    },
  })("@/features/schedule/ScheduleSection");
  const render = () => {
    for (let attempt = 0; attempt < 10; attempt++) {
      cursor = 0; dirty = false; effects = [];
      const html = renderToStaticMarkup(React.createElement(ScheduleSection));
      if (dirty) continue; // React discards effects of a render-phase state update.
      effects.forEach((effect) => effect());
      if (!dirty) return html;
    }
    assert.fail("the schedule did not settle after navigation");
  };

  render(); // Remember 11/21 in Bundesliga, then push EPL with the same date.
  competitions = [39]; render();
  period = { ...period, start: "2026-11-22", dates: period.dates.slice(1) };
  assert.ok(render().includes("11/22(일) 경기로 이동했습니다."));
  assert.equal(date, "2026-11-22");
  // Back restores the same vanished date with Bundesliga: its next match is 11/23.
  date = "2026-11-21"; competitions = [78];
  assert.ok(render().includes("11/23(월) 경기로 이동했습니다."));
  assert.equal(date, "2026-11-23");
});

test("team statistics read in Korean, Free Kicks included (desktop review 2026-11-24)", () => {
  const { statLabel } = loader()("@/features/match/model");
  assert.equal(statLabel({ key: "Free Kicks" }), "프리킥");
  assert.equal(statLabel({ key: "Corner Kicks" }), "코너킥");
  assert.equal(statLabel({ key: "Unknown Stat" }), "Unknown Stat"); // a new provider key stays readable
});

// ---- 04 7: lineup pitch (grid check, kit colours, slots, icons, old ratings address) ----

const xi = (grids, formation = "4-3-3") => ({
  side: "home", formation, coach: null, colors: null, substitutes: [],
  startXi: grids.map((grid, i) => ({ playerId: i + 1, number: i + 1, name: `P${i + 1}`, position: null, grid })),
});
const GRID_433 = ["1:1", "2:4", "2:3", "2:2", "2:1", "3:3", "3:2", "3:1", "4:3", "4:2", "4:1"];

test("lineup grid: a team is drawn only when its 11 slots are complete and consistent", () => {
  const { lineupGridOk } = loader()("@/features/match/lineup");
  assert.equal(lineupGridOk(xi(GRID_433)), true);
  assert.equal(lineupGridOk(xi(GRID_433, null)), true); // no formation: slots alone
  assert.equal(lineupGridOk(xi(GRID_433.slice(0, 10))), false); // 10 starters
  assert.equal(lineupGridOk(xi([...GRID_433.slice(0, 10), null])), false); // a slot missing
  assert.equal(lineupGridOk(xi([...GRID_433.slice(0, 10), "4:2"])), false); // duplicate slot
  assert.equal(lineupGridOk(xi([...GRID_433.slice(0, 10), "4:5"])), false); // column outside the row
  assert.equal(lineupGridOk(xi([...GRID_433.slice(0, 10), "x:1"])), false); // malformed
  assert.equal(lineupGridOk(xi(["1:1", "1:2", ...GRID_433.slice(2)])), false); // two goalkeepers
  assert.equal(lineupGridOk(xi(GRID_433.map((g) => (g.startsWith("4:") ? `5:${g[2]}` : g)))), false); // row 4 skipped
  assert.equal(lineupGridOk(xi(GRID_433, "4-2-3-1")), false); // formation disagrees with the rows
  const outfieldInGoal = xi(GRID_433);
  outfieldInGoal.startXi[0].position = "D";
  assert.equal(lineupGridOk(outfieldInGoal), false);
  const keeperOutfield = xi(GRID_433);
  keeperOutfield.startXi[1].position = "G";
  assert.equal(lineupGridOk(keeperOutfield), false);
  const keeper = xi(GRID_433);
  keeper.startXi[0].position = "G";
  assert.equal(lineupGridOk(keeper), true);
});

test("lineup slots: home on top attacking down (its left on screen right), away at the bottom", () => {
  const { slotPosition } = loader()("@/features/match/lineup");
  const home = (row, column, size) => slotPosition({ row, column }, 4, size, "home");
  const away = (row, column, size) => slotPosition({ row, column }, 4, size, "away");
  assert.deepEqual(JSON.parse(JSON.stringify(home(1, 1, 1))), { x: 0.5, y: 0.055 });
  assert.equal(home(2, 1, 4).x, 0.875); // left back: right side of the screen
  assert.equal(away(2, 1, 4).x, 0.125); // left back: left side of the screen
  assert.ok(Math.abs(away(1, 1, 1).y - 0.945) < 1e-9);
  assert.ok(home(4, 1, 3).y < 0.5 && away(4, 1, 3).y > 0.5); // forwards stay in their half
});

test("kit colours: provider first, default home shirt otherwise, away changes only on a clash", () => {
  const { teamKits, DEFAULT_HOME, DEFAULT_AWAY, shirtOutline } = loader()("@/features/match/lineup");
  const red = { primary: "#da291c", number: "#ffffff", border: "#000000" };
  const sky = { primary: "#6cabdd", number: "#1c2c5b", border: null };
  const plain = (value) => JSON.parse(JSON.stringify(value));
  assert.deepEqual(plain(teamKits(red, sky)), { home: { ...red }, away: { ...sky, border: "#0f172a59" } });
  // No colours at all: both would wear the default home shirt -> away switches.
  assert.deepEqual(plain(teamKits(null, null)), plain({ home: DEFAULT_HOME, away: DEFAULT_AWAY }));
  // One team without colour wears the default home shirt when it does not clash.
  assert.equal(teamKits(red, null).away.primary, DEFAULT_HOME.primary);
  // Provider colours that clash: the away team changes (red vs red -> a third colour).
  assert.equal(teamKits(red, { primary: "#c8102e", number: null, border: null }).away.primary, "#1e3a8a");
  // An unreadable provider number colour is replaced by dark or white.
  assert.equal(teamKits({ primary: "#ffffff", number: "#fefefe", border: null }, null).home.number, "#0f172a");
  // A grass-green shirt gets a white outline.
  assert.equal(shirtOutline({ primary: "#256045", number: "#fff", border: "#000000" }), "#ffffff");
  assert.equal(shirtOutline(DEFAULT_AWAY), DEFAULT_AWAY.border);
});

test("lineup icons come from the player statistics by player id, never by name", () => {
  const { playerFacts, ratingTier } = loader()("@/features/match/lineup");
  const lineup = {
    side: "home", formation: null, coach: null, colors: null,
    startXi: [
      { playerId: 1, number: 9, name: "Scorer", position: "F", grid: "1:1" },
      { playerId: 2, number: 8, name: "Off", position: "M", grid: null },
      { playerId: null, number: 7, name: "No id", position: "M", grid: null },
      { playerId: 4, number: 4, name: "Sent off", position: "D", grid: null },
    ],
    substitutes: [
      { playerId: 5, number: 17, name: "On", position: "F", grid: null },
      { playerId: 6, number: 30, name: "Bench", position: "G", grid: null },
    ],
  };
  const stat = (playerId, minutes, extra = {}) => ({
    playerId, name: "x", photoUrl: null, side: "home", rating: 7.2, minutes,
    goals: 0, assists: 0, yellowCards: 0, redCards: 0, captain: false, ...extra,
  });
  const facts = playerFacts(lineup, [
    stat(1, 90, { goals: 2, assists: 1, yellowCards: 1, captain: true }),
    stat(2, 68),
    stat(4, 40, { redCards: 1 }),
    stat(5, 22),
    { ...stat(7, 90), name: "No id" }, // a stats row for another id is not matched by name
    stat(6, 0, { rating: null }),
  ]);
  assert.deepEqual([...facts.get(1).icons], ["goal", "goal", "assist", "yellow", "captain"]);
  assert.deepEqual([...facts.get(2).icons], ["subOut"]);
  assert.deepEqual([...facts.get(4).icons], ["red"]); // sent off, not substituted
  assert.deepEqual([...facts.get(5).icons], ["subIn"]);
  assert.equal(facts.get(5).played, true);
  assert.equal(facts.get(6).played, false);
  assert.equal(facts.size, 5); // the starter without an id gets nothing
  assert.deepEqual([8.1, 7, 6.9, 5.9].map(ratingTier), ["top", "good", "fair", "low"]);
});

test("old ?tab=ratings opens the lineup tab; no or unknown tab leaves the choice to the records", () => {
  const h = hooks();
  const { recordTabOf } = loader({ ...leaves, react: h.react })("@/features/match/MatchDetail");
  assert.deepEqual(["ratings", "lineups", "stats", "timeline", "video", "x", null].map(recordTabOf),
    ["lineups", "lineups", "stats", "timeline", "video", null, null]);
});

test("record tabs: lineup first when provided, video only when opened, frozen default (2026-12-14)", () => {
  const lineup = [{ side: "home", formation: "4-3-3", startXI: [], substitutes: [] }];
  const withLineup = { ...records, lineups: { status: "available", data: lineup } };
  const render = (data, props, h = hooks()) => {
    let current = data;
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": { useQuery: () => ({ data: { data: current, meta: { updatedAt: null } }, refetch() {} }) },
      "./queries": { matchRecordsQuery: () => ({}) },
      "./LineupPitch": { LineupsView: () => "LINEUP_VIEW", LineupState: () => "LINEUP_STATE" },
      "./MatchVideoPanel": { MatchVideoPanel: () => "VIDEO_PANEL" },
    });
    const { MatchRecords } = load("@/features/match/MatchRecords");
    const draw = (next) => { current = next ?? current; return h.render(MatchRecords, props).html; };
    return { draw };
  };
  const tabsOf = (html) => [...html.matchAll(/role="tab"[^>]*>([^<]+)</g)].map((m) => m[1]);
  const selected = (html) => html.match(/role="tab" [^>]*aria-selected="true"[^>]*>([^<]+)</)?.[1]
    ?? html.match(/aria-selected="true"[^>]*role="tab"[^>]*>([^<]+)</)?.[1];
  const base = { info: info("finished"), tab: null, onTab() {} };

  // No ?tab=: the lineup when provided, otherwise the timeline.
  assert.equal(selected(render(withLineup, base).draw()), "라인업");
  assert.equal(selected(render(records, base).draw()), "타임라인");
  // A lineup arriving mid-match does not move the tab chosen from the first records.
  const live = { ...base, info: info("live") };
  const h = hooks();
  const view = render(records, live, h);
  assert.equal(selected(view.draw()), "타임라인");
  assert.equal(selected(view.draw(withLineup)), "타임라인");
  // An explicit valid tab is kept.
  assert.equal(selected(render(withLineup, { ...base, tab: "stats" }).draw()), "팀 통계");

  // Video tab: only when the server opened it; ?tab=video otherwise falls back to the default.
  const closed = render(withLineup, { ...base, tab: "video" }).draw();
  assert.deepEqual(tabsOf(closed), ["라인업", "타임라인", "팀 통계"]);
  assert.equal(selected(closed), "라인업");
  assert.doesNotMatch(closed, /VIDEO_PANEL/);
  const opened = render(withLineup, { ...base, info: { ...info("finished"), videoAvailable: true }, tab: "video" }).draw();
  assert.deepEqual(tabsOf(opened), ["라인업", "타임라인", "팀 통계", "영상"]);
  assert.equal(selected(opened), "영상");
  assert.match(opened, /VIDEO_PANEL/);
  // Abandoned: the timeline only, whatever the URL says.
  const abandoned = render(withLineup, { ...base, info: { ...info("abandoned"), videoAvailable: true }, tab: "video" }).draw();
  assert.deepEqual(tabsOf(abandoned), []);
  assert.match(abandoned, /<h2[^>]*>타임라인</);
});

test("pre-kickoff lineup reads follow the server checks (T-40/-30/-20/-10/0, one minute after)", () => {
  const { prematchRefetchDelay } = loader()("@/features/match/lineup");
  const kickoff = "2026-12-07T20:00:00Z";
  const at = (iso) => Date.parse(iso);
  const min = 60_000;
  assert.equal(prematchRefetchDelay(kickoff, at("2026-12-07T18:00:00Z")), 81 * min); // first read T-39
  assert.equal(prematchRefetchDelay(kickoff, at("2026-12-07T19:21:00Z")), 0 * min + 10 * min); // T-29
  assert.equal(prematchRefetchDelay(kickoff, at("2026-12-07T19:55:00Z")), 6 * min); // T+1 read
  assert.equal(prematchRefetchDelay(kickoff, at("2026-12-07T20:01:00Z")), false);
});

test("before kickoff the lineup shows starters only: no ratings, icons or substitutes (Figma 838:19035)", () => {
  const h = hooks();
  const { LineupsView } = loader({ ...leaves, react: h.react })("@/features/match/LineupPitch");
  const lineup = (side) => ({
    side, formation: "4-3-3", coach: "Coach", colors: null, substitutes: [{ playerId: 99, number: 12, name: "Bench", position: "G", grid: null }],
    startXi: GRID_433.map((grid, i) => ({ playerId: i + 1, number: i + 1, name: `${side}${i + 1}`, position: null, grid })),
  });
  const html = h.render(LineupsView, { lineups: [lineup("home"), lineup("away")], ratings: [], names: { home: "팀 50", away: "팀 42" }, prematch: true }).html;
  assert.equal((html.match(/aria-label="home\d+, \d+번"/g) ?? []).length, 11);
  assert.doesNotMatch(html, /평점|교체 명단|Bench/);
  assert.match(html, /공식 발표된 선발 명단입니다\./);
  assert.match(html, /h-\[880px\] lg:h-\[1100px\]/);
});

for (const isPending of [true, false]) {
  test(`official lineup stays mounted while head-to-head is ${isPending ? "loading" : "failed"}`, () => {
    const h = hooks();
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": { useQuery: () => ({ data: undefined, isPending, isError: !isPending, refetch() {} }) },
      "./queries": { headToHeadQuery: () => ({}) },
      "./PrematchLineup": { PrematchLineup: () => React.createElement("section", null, "independent official lineup") },
    });
    const { HeadToHeadSection } = load("@/features/match/HeadToHeadSection");
    const html = h.render(HeadToHeadSection, { info: info("scheduled") }).html;
    assert.match(html, /independent official lineup/);
    assert.match(html, /최근 5경기 흐름/);
    if (!isPending) assert.match(html, /상대 전적을 불러오지 못했습니다/);
    const postponed = h.render(HeadToHeadSection, { info: info("postponed") }).html;
    assert.doesNotMatch(postponed, /independent official lineup/);
  });
}

for (const source of ["collector", "browser", "none"]) {
  test(`official lineup preserves its stored players and reports ${source} refresh failure`, () => {
    const h = hooks();
    const load = loader({ react: h.react,
      "@tanstack/react-query": { useQuery: () => ({
        data: { data: { lineups: { status: "available", data: [{ side: "home" }], refreshFailed: source === "collector" } } },
        isError: source === "browser", isPending: false, refetch() {},
      }) },
      "./queries": { matchRecordsQuery: () => ({}) },
      "./LineupPitch": {
        LineupsView: () => React.createElement("div", null, "kept starters"),
        LineupState: () => { assert.fail("stored lineup replaced by a state card"); },
      },
    });
    const { PrematchLineup } = load("@/features/match/PrematchLineup");
    const html = h.render(PrematchLineup, { info: info("scheduled") }).html;
    assert.match(html, /kept starters/);
    if (source === "none") assert.doesNotMatch(html, /갱신하지 못했습니다/);
    else {
      assert.match(html, /role="alert"/);
      assert.match(html, /라인업을 갱신하지 못했습니다/);
      assert.match(html, /다시 확인/);
    }
  });
}

test("video tab: consent per video and per scope before any YouTube data, no autoplay (2026-12-14, Codex N1·N6·R1·S1·R7)", () => {
  const video = { videoId: "abc_123", title: "맨유 vs 코번트리 하이라이트", kind: "highlight",
    channelTitle: "쿠팡플레이 스포츠", language: "ko", url: "https://www.youtube.com/watch?v=abc_123", playable: true };
  const linkOnly = { ...video, kind: "key_moments", playable: false };
  const invalidated = [];
  // One panel whose consent state lives across renders, as in the browser.
  const store = { consent: null, blocked: null };
  const panel = (data) => {
    const h = hooks();
    let n = 0; // the panel's first state is the consent, the second the player's "not here"
    const react = { ...h.react, useState: (initial) => {
      const i = n++;
      if (i === 0) return [store.consent, (value) => { store.consent = value; }];
      if (i === 1) return [store.blocked, (value) => { store.blocked = value; }];
      return h.react.useState(initial);
    } };
    const load = loader({ ...leaves, react,
      "@tanstack/react-query": {
        useQuery: () => ({ data: data && { data, meta: {} }, isPending: !data, refetch() {} }),
        useQueryClient: () => ({ invalidateQueries: (options) => invalidated.push(options) }),
      },
      "./queries": { matchVideoQuery: () => ({}) },
    });
    const { MatchVideoPanel } = load("@/features/match/MatchVideoPanel");
    return h.render(MatchVideoPanel, { fixtureId: 1 }).html;
  };
  const fromApi = /<iframe|youtube-nocookie|watch\?v=|맨유 vs 코번트리|쿠팡플레이 스포츠/;

  // Before consent: nothing from the YouTube API, nothing from YouTube.
  const gate = panel({ video });
  assert.doesNotMatch(gate, fromApi);
  assert.match(gate, /YouTube 공식 영상[\s\S]*aria-describedby="test-id"[^>]*>동의하고 재생</);
  const notice = gate.match(/<div id="test-id"[^>]*>([\s\S]*)<\/div><\/div>$/)?.[1] ?? "";
  assert.match(notice, /IP 주소, 브라우저·기기 정보, 재생 기록, KickTab 사이트의\s*출처 주소\(https:\/\/kicktab\.app\)/);
  assert.match(notice, /Google LLC\(미국 등 Google 데이터센터 소재\s*국가\)가 이용자 브라우저에서 HTTPS로 직접 수집할 수 있습니다/);
  assert.match(notice, /KickTab은 회원 정보를 플레이어에 전달하지 않으며/);
  assert.match(notice, /브라우저 설정에 따라 쿠키 등 식별자가 전송되거나/);
  assert.match(notice, /버튼을 누르면 위 내용과[\s\S]*href="\/privacy"[\s\S]*동의하는 것으로 봅니다/);
  assert.match(notice, /href="https:\/\/www\.youtube\.com\/t\/terms"/);
  assert.match(notice, /href="\/privacy#article-6"[^>]*>제6조 YouTube 정보 처리<\/a>/);
  assert.match(notice, /href="https:\/\/support\.google\.com\/policies\?p=privpol_privts"/);
  assert.match(notice, /플레이어 안의 재생 버튼으로/);

  // A link-only video: its own consent, then the link; never the player.
  const linkGate = panel({ video: linkOnly });
  assert.doesNotMatch(linkGate, fromApi);
  assert.match(linkGate, />동의하고 보기</);
  assert.match(linkGate, /재생 전에 다시 동의를 받습니다/);
  store.consent = { videoId: "abc_123", scope: "link" };
  const link = panel({ video: linkOnly });
  assert.match(link, />주요 장면<[\s\S]*YouTube · 쿠팡플레이 스포츠 · 한국어/);
  assert.match(link, /이 영상은 여기서 재생할 수 없습니다\./);
  assert.match(link, /href="https:\/\/www\.youtube\.com\/watch\?v=abc_123"[^>]*>YouTube에서 보기</);
  assert.doesNotMatch(link, /<iframe/);
  // S1: the same video becomes embeddable — the link consent never loads the player.
  const upgraded = panel({ video });
  assert.doesNotMatch(upgraded, /<iframe/);
  assert.match(upgraded, />동의하고 재생</);

  // After play consent for this video: the player, never autoplay.
  store.consent = { videoId: "abc_123", scope: "play" };
  const player = panel({ video });
  assert.match(player, /<iframe[^>]*src="https:\/\/www\.youtube-nocookie\.com\/embed\/abc_123\?rel=0&amp;enablejsapi=1&amp;origin=[^"]*"/);
  assert.doesNotMatch(player, /autoplay/);
  assert.match(player, /referrerPolicy="strict-origin-when-cross-origin"|referrerpolicy="strict-origin-when-cross-origin"/);
  assert.match(player, /min-h-\[200px\][^"]*min-w-\[200px\]|min-w-\[200px\][^"]*min-h-\[200px\]/);
  assert.match(player, />하이라이트<[\s\S]*YouTube · 쿠팡플레이 스포츠 · 한국어/);
  // The player says "not here": the owner blocks other sites -> its link; removed -> no link.
  store.blocked = { videoId: "abc_123", why: "owner" };
  const owner = panel({ video });
  assert.match(owner, /채널 설정으로 이 영상은 여기서 재생할 수 없습니다\./);
  assert.match(owner, />YouTube에서 보기</);
  assert.doesNotMatch(owner, /<iframe/);
  store.blocked = { videoId: "abc_123", why: "gone" };
  const gone = panel({ video });
  assert.match(gone, /삭제되었거나 비공개로 바뀌어 볼 수 없습니다/);
  assert.doesNotMatch(gone, /<iframe|watch\?v=/);
  // Another video id: the old "not here" does not apply.
  assert.match(panel({ video: { ...video, videoId: "other_1" } }), /동의하고 재생/);
  store.blocked = null;
  // Another video (the answer changed after a refresh): asked again.
  assert.doesNotMatch(panel({ video: { ...video, videoId: "other_1" } }), /<iframe/);

  // The video disappears: consent ends, the match info is read again; when it comes back, ask.
  assert.match(panel({ video: null }), /공개된 공식 영상이 없습니다/);
  assert.equal(store.consent, null);
  store.blocked = { videoId: "abc_123", why: "owner" };
  panel({ video: null });
  assert.equal(store.blocked, null); // a video coming back gets a fresh player
  assert.ok(invalidated.length >= 1 && invalidated.every((o) => JSON.stringify(o.queryKey) === JSON.stringify(["matches", "info", { id: 1 }])));
  assert.doesNotMatch(panel({ video }), /<iframe/);
  assert.doesNotMatch(panel(undefined), /공개된 공식 영상이 없습니다|<iframe/); // loading

  const { videoStep } = loader({ ...leaves })("@/features/match/MatchVideoPanel");
  assert.equal(videoStep({ videoId: "abc_123", scope: "link" }, video), "gate-play");
  assert.equal(videoStep({ videoId: "abc_123", scope: "play" }, linkOnly), "link");
  assert.equal(videoStep({ videoId: "x", scope: "play" }, video), "gate-play");
  assert.equal(videoStep(null, null), "empty");
});

test("video tab survives a records failure; video reads refresh within a minute (Codex N7·N8)", () => {
  const render = (props) => {
    const h = hooks();
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": { useQuery: () => ({ data: undefined, isPending: false, isError: true,
        error: new Error("503"), refetch() {} }) },
      "./queries": { matchRecordsQuery: () => ({}) },
      "./LineupPitch": { LineupsView: () => "LINEUP_VIEW", LineupState: () => "LINEUP_STATE" },
      "./MatchVideoPanel": { MatchVideoPanel: () => "VIDEO_PANEL" },
    });
    const { MatchRecords } = load("@/features/match/MatchRecords");
    return h.render(MatchRecords, props).html;
  };
  const opened = { ...info("finished"), videoAvailable: true };
  const video = render({ info: opened, infoUpdatedAt: 1, tab: "video", onTab() {} });
  assert.match(video, /VIDEO_PANEL/);
  assert.match(video, /role="tab"[^>]*>영상</);
  const timeline = render({ info: opened, infoUpdatedAt: 1, tab: null, onTab() {} });
  assert.match(timeline, /경기 기록을 불러오지 못했습니다/);
  assert.doesNotMatch(timeline, /VIDEO_PANEL/);
  const noVideo = render({ info: info("finished"), infoUpdatedAt: 1, tab: "video", onTab() {} });
  assert.doesNotMatch(noVideo, /role="tab"/);

  const { matchVideoQuery } = loader()("@/features/match/queries");
  const options = matchVideoQuery(1);
  assert.equal(options.staleTime, 60_000);
  assert.equal(options.refetchOnWindowFocus, true); // the app default is false (Codex R7)
});
