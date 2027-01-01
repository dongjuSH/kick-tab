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
  const noScore = { home: 1, away: 1, penaltyHome: null, penaltyAway: null };
  const show = (events, statusCode, elapsed, score = noScore) =>
    Array.from(timelineRows(events, { statusCode, match: { elapsed, score } }), (row) =>
      row.kind === "period" ? `${row.minute} ${row.label}` : row.kind === "shootout" ? `S ${row.score} x${row.rounds.length}` : `${row.event.elapsed}${row.event.extra ? `+${row.event.extra}` : ""}`);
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
    Array.from(timelineRows(events, { statusCode, match: { elapsed, score: noScore } }), (row) =>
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
  // A shootout: no minute of its own; extra time only when an event of it is stored (Codex N6).
  const kick = (elapsed, detail = "Penalty", side = "home") => ({ ...ev(elapsed), detail, side, shootout: true });
  const other = (elapsed, detail) => kick(elapsed, detail, "away");
  assert.deepEqual(show([ev(100)], "PEN", null),
    ["PK 경기 종료", "120′ 연장 종료", "100", "90′ 후반 종료", "45′ 전반 종료"]);
  assert.deepEqual(show([ev(20), ev(90, 1), kick(91), other(92)], "PEN", null),
    ["PK 경기 종료", "S null x1", "90′ 후반 종료", "90+1", "45′ 전반 종료", "20"]);
  // In a match with extra time the kicks stay above it, whatever minutes they carry.
  assert.deepEqual(show([kick(91), ev(105), other(121)], "PEN", null),
    ["PK 경기 종료", "S null x1", "120′ 연장 종료", "105", "90′ 후반 종료", "45′ 전반 종료"]);
  assert.deepEqual(show([ev(20), kick(120)], "P", 120),
    ["PK 승부차기 진행 중", "S null x1", "90′ 후반 종료", "45′ 전반 종료", "20"]);
  // A kick the provider did not mark does not prove extra time (Codex N16).
  assert.deepEqual(show([ev(20), { ...kick(91), shootout: false }], "PEN", null),
    ["PK 경기 종료", "91", "90′ 후반 종료", "45′ 전반 종료", "20"]);
  // The provider's score makes the block even without a kick; it is not counted from the kicks.
  const four = { ...noScore, penaltyHome: 4, penaltyAway: 2 };
  assert.deepEqual(show([], "PEN", null, four),
    ["PK 경기 종료", "S 4 : 2 x0", "90′ 후반 종료", "45′ 전반 종료"]);
  // Records that are not whole make no rounds (Codex N18): a side twice in a row, a result that
  // is neither, goals that do not make the final score.
  const one = { ...noScore, penaltyHome: 1, penaltyAway: 0 };
  const rounds = (events, score, code = "PEN") => show(events, code, null, score)[1];
  assert.equal(rounds([kick(91), other(92, "Missed Penalty")], one), "S 1 : 0 x1");
  assert.equal(rounds([kick(91), other(92), other(93), kick(94)], noScore), "S null x0");
  assert.equal(rounds([kick(91), other(92, "Penalty cancelled")], one), "S 1 : 0 x0");
  assert.equal(rounds([kick(91), other(92)], one), "S 1 : 0 x0");
  // During the shootout the score may lag behind the kicks.
  assert.equal(rounds([kick(91), other(92)], one, "P"), "S 1 : 0 x1");
  // A kick without a team belongs to no round and keeps its own row.
  assert.deepEqual(show([kick(91), { ...kick(92), side: null }], "PEN", null, four),
    ["PK 경기 종료", "92", "S 4 : 2 x0", "90′ 후반 종료", "45′ 전반 종료"]);
  const { eventText, minuteText } = loader()("@/features/match/model");
  assert.equal(eventText(kick(91)), "승부차기 성공 · A");
  assert.equal(eventText(kick(91, "Missed Penalty")), "승부차기 실축 · A");
  assert.equal(minuteText(kick(91)), "PK");
  // Unknown or ruling codes: events only.
  assert.deepEqual(show([ev(30)], "AWD", null), ["30"]);
});

test("a shootout is one block: a line per round, latest on top, result icons apart from goals", () => {
  const kick = (side, player, detail = "Penalty") =>
    ({ elapsed: 91, extra: null, side, type: "goal", detail, player, assist: null, shootout: true });
  const { shootoutRounds } = loader()("@/features/match/model");
  const kicks = [kick("home", "A"), kick("away", "B", "Missed Penalty"), kick("home", null), kick("away", "C"), kick("home", "D")];
  // The first kicker's side does not matter: kicks pair by their order within each side.
  for (const order of [kicks, [kicks[1], kicks[0], kicks[3], kicks[2], kicks[4]]]) {
    assert.deepEqual(JSON.parse(JSON.stringify(shootoutRounds(order))), [
      { round: 3, home: { player: "D", scored: true }, away: null },
      { round: 2, home: { player: null, scored: true }, away: { player: "C", scored: true } },
      { round: 1, home: { player: "A", scored: true }, away: { player: "B", scored: false } },
    ]);
  }
  const none = { status: "not_provided", data: null };
  const draw = (data, score, status = "finished", statusCode = "PEN", others = {}) => {
    const h = hooks();
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": { useQuery: () => ({
        data: { data: { ...records, events: data ? { status: "available", data } : none, ...others }, meta: { updatedAt: null } }, refetch() {},
      }) },
      "./queries": { matchRecordsQuery: () => ({}) },
    });
    const base = info(status);
    return h.render(load("@/features/match/MatchRecords").MatchRecords, {
      info: { ...base, statusCode, match: { ...base.match, score: { ...base.match.score, ...score } } },
      tab: "timeline", onTab() {},
    }).html;
  };
  const html = draw(kicks, { penaltyHome: 3, penaltyAway: 1 });
  assert.match(html, /승부차기 3 : 1/);
  assert.equal(html.match(/var\(--color-live\)/g).length, 4);
  assert.equal(html.match(/text-error/g).length, 1);
  assert.ok(html.indexOf("3번째 키커") < html.indexOf("1번째 키커"));
  assert.match(html, /선수 이름 미제공 성공/);
  assert.doesNotMatch(html, /세부 기록이 제공되지 않았습니다|승부차기 성공/);
  assert.match(draw([], { penaltyHome: 3, penaltyAway: 1 }), /승부차기 3 : 1[\s\S]*세부 기록이 제공되지 않았습니다/);
  // During the shootout the kicks may still come: no such note. Without kicks and score, no block.
  assert.doesNotMatch(draw([], { penaltyHome: 0, penaltyAway: 0 }, "live", "P"), /세부 기록이/);
  assert.doesNotMatch(draw([], {}), /승부차기/);
  // The score shows without the events, and without any record at all (Codex N17).
  const nothing = { statistics: none, lineups: none, players: none };
  for (const others of [{}, nothing]) {
    assert.match(draw(null, { penaltyHome: 2, penaltyAway: 1 }, "finished", "PEN", others),
      /승부차기 2 : 1[\s\S]*세부 기록이 제공되지 않았습니다/);
  }
  assert.match(draw(null, {}, "finished", "PEN", nothing), /경기 기록 미제공/);
  assert.doesNotMatch(draw(null, {}), /승부차기|후반 종료/);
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

test("round names are Korean by competition, a name without a rule stays as it came (Figma 1092:25497)", () => {
  const { roundText } = loader()("@/lib/format/match");
  const rules = {
    // Same in every competition (39 Premier League, 15 Club World Cup, 531 UEFA Super Cup).
    39: { "Regular Season - 11": "11라운드" },
    15: {
      "Group Stage - 3": "조별리그 3차전", "8th Finals": "16강", "Quarter-finals": "8강", "Semi-finals": "4강", Final: "결승",
    },
    531: { Final: "결승" },
    61: { "Regular Season - 34": "34라운드", Final: "승강 플레이오프" },
    78: { "Regular Season - 1": "1라운드", Final: "승강 플레이오프" },
    45: {
      "Extra Preliminary Round": "추가 예비 예선", "Extra Preliminary Round Replays": "추가 예비 예선 재경기",
      "Preliminary Round": "예비 예선", "Preliminary Round Replays": "예비 예선 재경기",
      "1st Round Qualifying": "예선 1라운드", "1st Round Qualifying Replays": "예선 1라운드 재경기",
      "2nd Round Qualifying": "예선 2라운드", "3rd Round Qualifying": "예선 3라운드", "4th Round Qualifying": "예선 4라운드",
      "1/128-finals": "1라운드", "1/128-finals Replays": "1라운드 재경기", "Round of 128": "2라운드",
      "Round of 64": "64강", "Round of 32": "32강", "Round of 16": "16강", "Quarter-finals": "8강", "Semi-finals": "4강", Final: "결승",
    },
    48: {
      "Preliminary Round": "예선", "1st Round": "1라운드", "Round of 128": "1라운드", "2nd Round": "2라운드",
      "Round of 64": "2라운드", "3rd Round": "32강", "Round of 32": "32강", "4th Round": "16강", "Round of 16": "16강", Final: "결승",
    },
    66: { "1/128-finals": "7라운드", "Round of 128": "8라운드", "Round of 64": "64강", "Round of 32": "32강", Final: "결승" },
    81: { "1st Round": "64강", "Round of 64": "64강", "2nd Round": "32강", "Round of 32": "32강", "Round of 16": "16강", Final: "결승" },
    137: {
      "Preliminary Round": "예선", "Round of 128": "예선", "1st Round": "1라운드", "Round of 64": "1라운드",
      "2nd Round": "2라운드", "Round of 32": "2라운드", "3rd Round": "16강", "Round of 16": "16강", "Quarter-finals": "8강", Final: "결승",
    },
    143: { "1/128-finals": "예선", "Round of 128": "1라운드", "Round of 64": "2라운드", "Round of 32": "32강", "Round of 16": "16강", Final: "결승" },
  };
  for (const id of [2, 3, 848]) {
    rules[id] = {
      "1st Qualifying Round": "예선 1라운드", "2nd Qualifying Round": "예선 2라운드", "3rd Qualifying Round": "예선 3라운드",
      "Play-offs": "예선 플레이오프", "Playoff round": "예선 플레이오프", "League Stage - 4": "리그 페이즈 4차전",
      "Round of 32": "플레이오프", "Round of 16": "16강", "Quarter-finals": "8강", "Semi-finals": "4강", Final: "결승",
    };
  }
  for (const [id, rounds] of Object.entries(rules)) {
    for (const [round, korean] of Object.entries(rounds)) assert.equal(roundText(round, Number(id)), korean, `${id} ${round}`);
  }
  // No rule, or a rule of another competition only: the provider's words, never a half translation.
  for (const [round, id] of [["Relegation Round", 61], ["Relegation Round Replays", 45], ["1st Round", 45], ["Play-offs", 39], ["Round of 128", 2]]) {
    assert.equal(roundText(round, id), round);
  }
  assert.equal(roundText(null, 45), null);
  assert.equal(roundText("", 45), null);
});

test("scoreboard and search description name the round the same way", () => {
  const h = hooks();
  const load = loader({ ...leaves, react: h.react });
  const { Scoreboard } = load("@/features/match/Scoreboard");
  const { matchDescription } = load("@/features/match/meta");
  const base = info("finished");
  for (const [id, round, korean] of [[45, "Round of 64", "64강"], [48, "Round of 64", "2라운드"], [137, "Round of 64", "1라운드"],
    [3, "Round of 32", "플레이오프"], [78, "Final", "승강 플레이오프"], [45, "Extra Preliminary Round Replays", "추가 예비 예선 재경기"]]) {
    const cup = { ...base, round, match: { ...base.match, competition: { ...base.match.competition, id, nameKo: "대회" } } };
    const { html } = h.render(Scoreboard, { info: cup, updatedAt: null, checkedAt: 0, heading: "경기" });
    assert.ok(html.includes(`  ·  ${korean}  ·  `), `${id} ${round}: ${html}`);
    assert.ok(matchDescription(cup).includes(` 대회 ${korean} `), matchDescription(cup));
    assert.ok(!html.includes(round) && !matchDescription(cup).includes(round));
  }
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

const contextView = (context, { status = "scheduled", column = true, id = 1, state = {}, afterRecent } = {}) => {
  const h = hooks();
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: context && { data: context }, refetch() {}, ...state }) },
    "./queries": { matchContextQuery: () => ({}) },
  });
  const value = info(status);
  const { MatchContextCards } = load("@/features/match/MatchContext");
  return h.render(MatchContextCards, { info: { ...value, match: { ...value.match, id } }, column, afterRecent }).html;
};
const past = (fixtureId, extra = {}) => ({ fixtureId, pageAvailable: true, kickoffDateKst: "2026-12-28",
  competition: "프리미어리그", opponentName: `상대${fixtureId}`, venue: "home", goalsFor: 2, goalsAgainst: 0, result: "W", ...extra });
const league = (id, nameKo) => ({ id, nameKo, shortName: nameKo });

test("around the match: results, table rows and next matches link to their pages (10 SEO)", () => {
  const team = (id) => ({ ...match("scheduled").home, id, nameKo: `팀 ${id}`, detailAvailable: true });
  const row = (id, rank, goalsDiff) => ({ rank, team: team(id), played: 17, goalsDiff, points: 17 });
  const next = { ...match("scheduled"), id: 900, kickoffDateKst: "2027-01-02", kickoffAt: "2027-01-02T12:30:00Z",
    timeConfirmed: true, home: team(7), away: team(50), competition: league(39, "프리미어리그") };
  const context = {
    home: { recent: [past(11), past(1), past(12, { pageAvailable: false, venue: "away", goalsFor: 0, goalsAgainst: 1, result: "L" })], next },
    away: { recent: [], next: null },
    table: { league: league(39, "프리미어리그"), season: 2026, seasonLabel: "2026-27", rows: [row(42, 3, 12), row(50, 15, -9)] },
  };
  const html = contextView(context);
  const text = html.replace(/<[^>]+>/g, "|");
  assert.match(html, /href="\/matches\/11"/);
  assert.doesNotMatch(html, /href="\/matches\/1"|href="\/matches\/12"/); // the open match; no page of ours
  assert.match(text, /12\.28\|+원정\|+상대12\|+프리미어리그\|+0 : 1\|+패/);
  assert.match(text, /최근 공식 경기 기록이 없습니다\./);
  assert.match(html, /href="\/teams\/42"/);
  assert.match(text, /\+12/);
  assert.match(html, /href="\/standings\?league=39&amp;season=2026"/);
  assert.match(text, /프리미어리그 전체 순위 보기/);
  assert.match(html, /href="\/matches\/900"/);
  assert.match(text, /팀 7 대 팀 50\|+01\.02 \(토\) 21:30 · 프리미어리그/);
  assert.match(text, /예정된 경기가 없습니다\./);
  assert.match(text, /이 경기 이후 가장 가까운 일정/);

  assert.match(contextView(context, { afterRecent: "라인업 자리" }), /최근 5경기.*라인업 자리.*리그 순위.*다음 경기/s);

  const over = contextView({ ...context, table: null, away: { recent: [], next } }, { status: "finished", column: false });
  assert.doesNotMatch(over, /리그 순위/);
  assert.equal((over.match(/href="\/matches\/900"/g) ?? []).length, 1); // the next match of both: once
  assert.match(over, /오늘 이후 가장 가까운 일정/);
  const unknown = { ...next, timeConfirmed: false };
  assert.match(contextView({ ...context, home: { recent: [], next: unknown } }), /01\.02 \(토\) 시간 미정/);
  const uefa = contextView({ ...context, table: { ...context.table, league: league(2, "UEFA 챔피언스리그") } });
  assert.match(uefa, /UEFA 챔피언스리그 리그 페이즈 · 2026-27/);
});

test("around the match: a failed read can be tried again and never hides the page (10 SEO)", () => {
  const html = contextView(null, { state: { isPending: false, isError: true } });
  assert.match(html, /최근 경기와 순위를 불러오지 못했습니다/);
  assert.match(html, /<button/);
  assert.match(contextView(null, { state: { isPending: false, isError: true }, afterRecent: "라인업 자리" }), /라인업 자리/);
  assert.match(contextView(null, { state: { isPending: true } }), /aria-busy|불러오는 중/);
});

test("the scoreboard names each team's league place, never a UEFA one (10 SEO)", () => {
  const ranks = (id) => loader({ "@tanstack/react-query": { useQuery: () => ({ data: { data: {
    table: { league: { id }, rows: [{ rank: 17, team: { id: 50 } }] } } } }) }, ...leaves, "./queries": { matchContextQuery: () => ({}) },
  })("@/features/match/MatchContext").useLeagueRanks(1);
  assert.equal(ranks(39).get(50), 17);
  assert.equal(ranks(2), undefined);
  const h = hooks();
  const { Scoreboard } = loader({ ...leaves, react: h.react })("@/features/match/Scoreboard");
  const props = { info: info("scheduled"), updatedAt: null, checkedAt: 0, heading: "경기" };
  assert.match(h.render(Scoreboard, { ...props, ranks: ranks(39) }).html, />홈 · 17위</);
  assert.match(hooks().render(loader({ ...leaves })("@/features/match/Scoreboard").Scoreboard ?? Scoreboard, props).html, />홈</);
});

test("HTTP 200 unavailable H2H has a retry button", () => {
  const h = hooks();
  const load = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: () => ({ data: { data: { meetings: { status: "unavailable", data: null } } }, refetch() {} }) },
    "./queries": { headToHeadQuery: () => ({}) },
  });
  const { html } = h.render(load("@/features/match/HeadToHeadSection").HeadToHeadSection, { info: info("scheduled") });
  assert.equal((html.match(/다시 확인<\/button>/g) ?? []).length, 1);
  assert.match(html, /상대 전적을 불러오지 못했습니다/);
});

test("head-to-head rows read 'home score away' from this match's home side, chips below (Figma 63:1909)", () => {
  const h = hooks();
  const meeting = (homeIsCurrentHome, scoreHome, scoreAway, extra = {}) => ({
    kickoffDateKst: "2026-04-12", competition: "프리미어리그", homeIsCurrentHome,
    scoreHome, scoreAway, penaltyHome: null, penaltyAway: null, ...extra,
  });
  const render = (meetings) => {
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": { useQuery: () => ({ data: { data: { meetings } }, refetch() {} }) },
      "./queries": { headToHeadQuery: () => ({}) },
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

const NO_STATS = { minutes: null, rating: null, goals: null, assists: null, yellowCards: null, redCards: null, captain: false };
const ev = (kind, elapsed = null, extra = null) => ({ kind, elapsed, extra });
const player = (playerId, number, name, extra = {}) => ({
  playerId, number, name, position: "M", grid: null, participation: "starter", events: [], ...extra,
  stats: { ...NO_STATS, ...extra.stats },
});
const side = (which, { starters = {}, bench = [], grids = GRID_433, formation = "4-3-3" } = {}) => ({
  side: which, formation, coach: `${which} coach`, colors: null, substitutes: bench,
  startXi: grids.map((grid, i) => ({ ...player(i + 1 + (which === "away" ? 100 : 0), i + 1, `${which}${i + 1}`, starters[i + 1]), position: null, grid })),
});
const lineupView = (props, h = hooks(), season = () => ({ data: undefined, isError: false, isFetching: true })) => {
  const asked = [];
  const { LineupsView } = loader({ ...leaves, react: h.react,
    "@tanstack/react-query": { useQuery: (options) => { asked.push(options.queryKey); return season(); }, queryOptions: (o) => o },
    "./queries": { playerSeasonQuery: (id, p) => ({ queryKey: [id, p] }) },
  })("@/features/match/LineupPitch");
  const html = h.render(LineupsView, { match: { id: 1, seasonLabel: "2026-27" }, names: { home: "팀 50", away: "팀 42" }, ...props }).html;
  return { html, asked };
};
const record = (p, season) => {
  const load = loader({ ...leaves,
    "@tanstack/react-query": { useQuery: () => season, queryOptions: (o) => o },
    "@/components/ui/Dialog": { Dialog: ({ title, children }) => React.createElement("div", null, title, children) },
    "./queries": { playerSeasonQuery: () => ({}) },
  });
  const { PlayerRecordDialog } = load("@/features/match/PlayerRecordDialog");
  return renderToStaticMarkup(React.createElement(PlayerRecordDialog, {
    open: true, onClose() {}, player: p, team: "팀 50", match: { id: 1, seasonLabel: "2026-27" },
  }));
};
const text = (html) => html.replace(/<svg.*?<\/svg>/gs, "").replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");
const LOADING = { data: undefined, isError: false, isFetching: true };

test("lineup pitch: real counts, substitutions on the shoulder in order, no badge without a rating", () => {
  const { html } = lineupView({ lineups: [
    side("home", { starters: {
      2: { events: [ev("goal", 1), ev("sub_out", 60)], stats: { goals: 4, assists: 2, yellowCards: 1, captain: true, rating: 8.1, minutes: 60 } },
      3: { events: [ev("sub_out", 25), ev("sub_in", 81)] },
    } }),
    side("away"),
  ] });
  assert.match(html, /aria-label="2번 home2 선수 기록 열기, 선발, 주장, 골 4회, 도움 2회, 경고 1회, 교체 아웃, 평점 8\.1"/);
  assert.match(html, /aria-label="3번 home3 선수 기록 열기, 선발, 교체 아웃, 교체 투입"/);
  const slot = (name) => html.slice(html.indexOf(`aria-label="${name}`)).split("</button>")[0];
  assert.match(slot("2번 home2"), /<\/svg>4<\/span>/); // not cut at three
  const back = slot("3번 home3");
  assert.ok(back.indexOf("#DC2626") > 0 && back.indexOf("#DC2626") < back.indexOf("#047857")); // off, then on
  assert.doesNotMatch(text(back), /—/); // no badge without a rating
  assert.ok(text(html).startsWith("|팀 50 · |4-3-3|감독 home coach|팀 42 · |4-3-3|감독 away coach|")); // both teams above the pitch
});

test("substitutes: the ones who played first, every time listed, the reason otherwise", () => {
  const bench = [
    player(20, 31, "Unused", { participation: "unused" }),
    player(21, 17, "Back off", { participation: "played", events: [ev("sub_in", 63), ev("sub_out", 90, 2)], stats: { rating: 6.4, minutes: 29 } }),
    player(22, 22, "No time", { participation: "played", events: [ev("goal", 70), ev("sub_out", 88)] }),
    player(23, 15, "Unknown", { participation: "unknown" }),
    player(null, 18, "Waiting", { participation: "waiting" }),
  ];
  const { html } = lineupView({ lineups: [side("home", { bench }), side("away", { grids: GRID_433.map(() => null), bench: [bench[0]] })] });
  const rows = [...html.matchAll(/<li>(.*?)<\/li>/gs)].map((m) => text(m[1]));
  const home = rows.slice(-6, -1);
  assert.deepEqual(home, [
    "|17|Back off|MF|63′|90+2′|6.4|", "|22|No time|MF|—|88′|—|", "|31|Unused|MF|출전 없음|",
    "|15|Unknown|MF|출전 정보 없음|", "|18|Waiting|MF|대기 중|",
  ]);
  // The listed team's players open the window too, its substitutes included.
  assert.equal((html.match(/선수 기록 열기/g) ?? []).length, 22 + 6);
  const { ratingTier } = loader()("@/features/match/lineup");
  assert.deepEqual([8.1, 7, 6.9, 5.9].map(ratingTier), ["top", "good", "fair", "low"]);
});

test("record window: confirmed numbers only, events by kind, substitutions in order", () => {
  const full = text(record(player(5, 4, "선수", {
    events: [ev("goal", 12), ev("assist", 21), ev("goal", 38), ev("sub_out", 25), ev("sub_in", 81), ev("yellow"), ev("own_goal", 45, 1)],
    stats: { minutes: 34, goals: 2, assists: 1, yellowCards: 1, redCards: 0, rating: null },
  }), LOADING));
  assert.match(full, /4번 선수\|경기 기준 · 팀 50 · 2026–27\|이 경기 기록\|출전\|34\|분\|득점\|2\|도움\|1\|평점\|—\|경고\|1\|회\|/);
  assert.match(full, /득점\|12′ · 38′\|자책골\|45\+1′\|도움\|21′\|교체 아웃\|25′\|교체 투입\|81′\|경고\|시각 미제공\|/);
  // No statistics: what an event confirms, "—" for the rest, never 0.
  const events = text(record(player(5, 4, "선수", { events: [ev("goal", 24)], stats: { goals: 1 } }), LOADING));
  assert.match(events, /확인된 항목만 수치로 표시합니다\.\|출전\|—\|득점\|1\|도움\|—\|평점\|—\|경고\|—\|/);
  for (const [participation, message] of [
    ["not_started", "경기 시작 전입니다. 이 경기 기록은 아직 없습니다."], ["waiting", "아직 출전하지 않았습니다."],
    ["unused", "이 경기에 출전하지 않았습니다."], ["unknown", "이 선수의 출전 여부를 확인할 수 없습니다."],
  ]) {
    const html = text(record(player(5, 4, "선수", { participation }), LOADING));
    assert.ok(html.includes(message) && !html.includes("|득점|"), participation);
  }
});

test("record window: an answer without the player keeps the window, and never opens a closed one", () => {
  const h = hooks();
  const RecordWindow = () => null;
  const load = loader({ ...leaves, react: h.react, "./PlayerRecordDialog": { PlayerRecordDialog: RecordWindow } });
  const { LineupsView } = load("@/features/match/LineupPitch");
  const bench = (extra) => [player(21, 17, "Sub", { participation: "waiting", ...extra })];
  const show = (subs) => {
    let tree;
    const props = {
      empty: React.createElement("p", null, "NO_LINEUP"),
      lineups: subs ? [side("home", { bench: subs }), side("away")] : [], match: { id: 1, seasonLabel: "2026-27" }, names: { home: "팀 50", away: "팀 42" },
    };
    // Twice, as React does after a state update while rendering.
    for (let pass = 0; pass < 2; pass += 1) h.renderTree(LineupsView, props, (made) => { tree = made; });
    const nodes = [tree].flat(Infinity);
    for (const node of nodes) nodes.push(...[node?.props?.children].flat(Infinity).filter((child) => child?.props));
    return { onOpen: nodes.find((node) => node.props.onOpen)?.props.onOpen, empty: nodes.some((node) => node.props.children === "NO_LINEUP"), window: nodes.find((node) => node.type === RecordWindow)?.props };
  };
  show(bench()).onOpen("home", bench()[0]);
  assert.deepEqual([show(bench()).window.open, show(bench()).window.player.participation], [true, "waiting"]);
  show(bench({ participation: "played", events: [ev("sub_in", 70)] }));
  // Left out for a moment: the last record seen stays in the open window.
  const gone = show([]).window;
  assert.deepEqual([gone.open, gone.player.participation], [true, "played"]);
  // The whole lineup left out: its state shows behind the same window.
  const nothing = show(null);
  assert.deepEqual([nothing.empty, nothing.window.open, nothing.window.player.participation], [true, true, "played"]);
  assert.deepEqual([show([]).empty, show([]).window.open], [false, true]);
  gone.onClose();
  assert.equal(show([]).window.open, false);
  assert.equal(show(bench()).window.open, false); // back again: still closed
});

test("record window season: every state is told apart and the match record always stays", () => {
  const line = { competition: { id: 2, nameKo: "UEFA 챔피언스리그", shortName: "UCL" }, appearances: 4, goals: null, assists: 2, rating: "7.41" };
  const answer = (data, updatedAt = null) => ({ data: { data: { competitions: [], partial: false, ...data }, meta: { updatedAt } }, isError: false, isFetching: false });
  const p = player(5, 4, "선수", { stats: { minutes: 90, rating: 7 } });
  const shown = (season, who = p) => {
    const html = text(record(who, season));
    assert.match(html, /이 경기 기록/);
    assert.match(html, /2026–27 · 팀 50 기록/); // always under the title
    return html;
  };
  const ok = shown(answer({ status: "available", competitions: [line] }, "2026-12-15T20:00:00Z"));
  assert.match(ok, /마지막 갱신 2026\.12\.16/); // KST day
  assert.match(ok, /UEFA 챔피언스리그\|4\|—\|2\|7\.4\|평점은 대회별 제공값입니다\./);
  assert.doesNotMatch(ok, /제공된 대회 기록만/);
  assert.match(shown(answer({ status: "available", competitions: [line], partial: true })), /제공된 대회 기록만 표시합니다\./);
  assert.match(shown(answer({ status: "no_team_records" })), /이 팀의 해당 시즌 기록이 없습니다\./);
  assert.match(shown(answer({ status: "no_player_records" })), /해당 시즌 이 선수의 기록이 없습니다\./);
  // A played competition without any record yet is not "no record".
  const some = shown(answer({ status: "no_player_records", partial: true }));
  assert.match(some, /확인된 대회에는 이 선수의 기록이 없습니다\. 일부 대회의 기록은 아직 없습니다\./);
  assert.doesNotMatch(some, /해당 시즌 이 선수의 기록이 없습니다/);
  const none = shown(answer({ status: "no_team_records", partial: true }));
  assert.match(none, /이 팀이 경기를 치른 대회의 시즌 기록이 아직 없습니다\./);
  assert.doesNotMatch(none, /이 팀의 해당 시즌 기록이 없습니다/);
  assert.match(shown(answer({ status: "not_collected" })), /아직 수집하지 않았습니다\./);
  assert.match(shown(LOADING), /시즌 기록을 불러오는 중입니다\./);
  assert.match(shown({ data: undefined, isError: true, isFetching: false, refetch() {} }), /불러오지 못했습니다\.\|다시 시도/);
  assert.doesNotMatch(shown(answer({ status: "not_collected" })), /마지막 갱신/);
  // No player id: nothing is asked.
  assert.match(shown({ get data() { assert.fail("asked without an id"); } }, { ...p, playerId: null }), /제공되지 않습니다\./);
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
      "./MatchVideoPanel": { MatchVideoPanel: ({ direct }) => (direct ? `VIDEO_PANEL_${direct.picked}` : "VIDEO_PANEL") },
    });
    const { MatchRecords } = load("@/features/match/MatchRecords");
    const draw = (next) => { current = next ?? current; return h.render(MatchRecords, props).html; };
    return { draw };
  };
  const tabsOf = (html) => [...html.matchAll(/role="tab"[^>]*>([^<]+)</g)].map((m) => m[1]);
  const selected = (html) => html.match(/role="tab" [^>]*aria-selected="true"[^>]*>([^<]+)</)?.[1]
    ?? html.match(/aria-selected="true"[^>]*role="tab"[^>]*>([^<]+)</)?.[1];
  let resets = 0;
  const base = { info: info("finished"), tab: null, onTab() {}, onTabReset: () => { resets += 1; } };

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
  assert.equal(resets, 1); // the address loses ?tab=video (replace), nothing else
  const opened = render(withLineup, { ...base, info: { ...info("finished"), videoAvailable: true }, tab: "video" }).draw();
  assert.deepEqual(tabsOf(opened), ["라인업", "타임라인", "팀 통계", "영상"]);
  assert.equal(selected(opened), "영상");
  assert.match(opened, /VIDEO_PANEL/);
  // Abandoned: the timeline only, whatever the URL says.
  const abandoned = render(withLineup, { ...base, info: { ...info("abandoned"), videoAvailable: true }, tab: "video" }).draw();
  assert.deepEqual(tabsOf(abandoned), []);
  assert.match(abandoned, /<h2[^>]*>타임라인</);

  // 2026-12-22 (Codex N3): with the switch on, a dimmed video tab where no video can be shown.
  resets = 0;
  const shownInfo = (status, more = {}) => ({ ...info(status), videoTabShown: true, videoAvailable: false, ...more });
  const dimmed = render(withLineup, { ...base, info: shownInfo("finished"), tab: "video" }).draw();
  assert.deepEqual(tabsOf(dimmed), ["라인업", "타임라인", "팀 통계", "영상"]);
  assert.match(dimmed, /aria-selected="false"[^>]*aria-disabled="true"[^>]*>영상<|aria-disabled="true"[^>]*>영상</);
  assert.equal(selected(dimmed), "라인업");
  assert.doesNotMatch(dimmed, /VIDEO_PANEL/);
  assert.match(dimmed, />영상: 공개된 공식 영상이 없습니다</);
  assert.equal(resets, 1);
  const liveDimmed = render(records, { ...base, info: shownInfo("live") }).draw();
  assert.match(liveDimmed, /aria-disabled="true"[^>]*>영상</);
  assert.equal(resets, 1); // no ?tab=video, nothing to drop
  // All four blocks missing and no video: the "not provided" card, no tab row.
  const none = { events: { status: "not_provided", data: null }, statistics: { status: "not_provided", data: null },
    lineups: { status: "not_provided", data: null }, players: { status: "not_provided", data: null } };
  assert.match(render(none, { ...base, info: shownInfo("finished") }).draw(), /경기 기록 미제공/);
  // The switch off (videoTabShown false): no tab at all.
  assert.deepEqual(tabsOf(render(records, { ...base, info: { ...info("finished"), videoTabShown: false } }).draw()), ["라인업", "타임라인", "팀 통계"]);

  // VIDEO_DIRECT_OPEN: by address the panel waits for the play button; the card says what opening
  // the tab does, with the YouTube terms and privacy policy article 6.
  const direct = render(withLineup, { ...base, info: shownInfo("finished", { videoAvailable: true, videoDirectOpen: true }), tab: "video" }).draw();
  assert.equal(selected(direct), "영상");
  assert.match(direct, /VIDEO_PANEL_false/);
  assert.match(direct, /YouTube 플레이어를 불러오며, Google이 이용 정보를 직접 수집할 수 있습니다/);
  assert.match(direct, /href="https:\/\/www\.youtube\.com\/t\/terms"[^>]*>YouTube 서비스 약관</);
  assert.match(direct, /href="\/privacy#article-6"[^>]*>KickTab 개인정보 처리방침\(제6조\)</);
  // Before the switch: the consent screen, no notice in the card.
  assert.doesNotMatch(opened, /직접 수집할 수 있습니다/);
});

test("record tabs select by arrow keys only in automatic mode (manual for direct video, 2026-12-22)", () => {
  for (const activation of ["auto", "manual"]) {
    const chosen = [];
    const focused = [];
    const { Tabs } = loader({ ...leaves, react: hooks().react })("@/components/ui/Tabs");
    const tree = Tabs({ items: [{ value: "a", label: "A" }, { value: "b", label: "B", disabled: true }, { value: "c", label: "C" }],
      value: "a", onChange: (v) => chosen.push(v), label: "t", idBase: "x", activation });
    const buttons = [];
    const walk = (node) => {
      if (!node || typeof node !== "object") return;
      if (Array.isArray(node)) return node.forEach(walk);
      if (node.props?.role === "tab") buttons.push(node);
      walk(node.props?.children);
    };
    walk(tree);
    buttons.forEach((button, i) => (button.props.ref ?? button.ref)({ focus: () => focused.push(i) }));
    buttons[0].props.onKeyDown({ key: "ArrowRight", preventDefault() {} });
    assert.deepEqual(focused, [2]); // the dimmed tab is skipped
    assert.deepEqual(chosen, activation === "auto" ? ["c"] : []);
    buttons[2].props.onClick();
    assert.deepEqual(chosen.at(-1), "c");
  }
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
  const bench = [player(99, 12, "Bench", { participation: "not_started" })];
  const starters = Object.fromEntries(GRID_433.map((_, i) => [i + 1, { participation: "not_started" }]));
  const { html, asked } = lineupView({ lineups: [side("home", { bench, starters }), side("away", { bench, starters })], prematch: true });
  assert.deepEqual(asked, []); // the season is asked only when a window is open
  assert.equal((html.match(/aria-label="\d+번 home\d+ 선수 기록 열기"/g) ?? []).length, 11);
  assert.doesNotMatch(html, /평점|교체 명단|Bench/);
  assert.match(html, /공식 발표된 선발 명단입니다\./);
  assert.match(html, /h-\[880px\] lg:h-\[1100px\]/);
});

for (const isPending of [true, false]) {
  test(`official lineup and the cards stay mounted while head-to-head is ${isPending ? "loading" : "failed"}`, () => {
    const view = (status, desktop = true) => {
      const h = hooks();
      const load = loader({ ...leaves, react: h.react,
        "@/lib/hooks/useMediaQuery": { useMediaQuery: () => desktop },
        "@tanstack/react-query": { useQuery: (o) => o.info ? { data: { data: { ...info(status), headToHeadAvailable: true }, meta: { updatedAt: null } }, dataUpdatedAt: 1 }
          : { data: undefined, isPending, isError: !isPending, refetch() {} } },
        "next/navigation": { usePathname: () => "/matches/1", useSearchParams: () => new URLSearchParams(), useRouter: () => ({}) },
        "@/lib/hooks/useHydrated": { useHydrated: () => true },
        "./queries": { matchInfoQuery: () => ({ info: true }), headToHeadQuery: () => ({}) },
        "./Scoreboard": { Scoreboard: () => null },
        "./MatchRecords": { RECORD_TABS: [], MatchRecords: () => null },
        "./ReviewSection": { ReviewSection: () => null },
        "./MatchContext": { MatchContextCards: ({ afterRecent }) => React.createElement("section", null, "around the match", afterRecent), useLeagueRanks: () => undefined },
        "./PrematchLineup": { PrematchLineup: () => React.createElement("section", null, "independent official lineup") },
      });
      return h.render(load("@/features/match/MatchDetail").MatchDetail, { id: 1 }).html;
    };
    const html = view("scheduled");
    // Markup follows the screen: on PC the lineup ends the left column, on phones it comes after
    // the recent results.
    assert.match(html, /independent official lineup.*around the match/s);
    const phone = view("scheduled", false);
    assert.match(phone, /around the match.*independent official lineup/s);
    assert.equal(phone.match(/independent official lineup/g).length, 1);
    if (!isPending) assert.match(html, /상대 전적을 불러오지 못했습니다/);
    assert.doesNotMatch(view("postponed"), /independent official lineup/);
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

  // VIDEO_DIRECT_OPEN (2026-12-30): no consent screen; the player only for a tab picked here.
  const directPanel = (data, direct) => {
    const h = hooks();
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": {
        useQuery: () => ({ data: data && { data, meta: {} }, isPending: !data, refetch() {} }),
        useQueryClient: () => ({ invalidateQueries() {} }),
      },
      "./queries": { matchVideoQuery: () => ({}) },
    });
    return h.render(load("@/features/match/MatchVideoPanel").MatchVideoPanel, { fixtureId: 1, direct }).html;
  };
  const cue = directPanel({ video }, { picked: false, onOpen() {} });
  assert.match(cue, /재생 단추를 누르면 YouTube 플레이어를 불러옵니다[\s\S]*>재생</);
  assert.doesNotMatch(cue, /<iframe|동의하고/);
  assert.match(cue, />하이라이트<[\s\S]*YouTube · 쿠팡플레이 스포츠 · 한국어/);
  assert.match(cue, /min-h-\[200px\]/); // the player's own size
  assert.match(directPanel({ video }, { picked: true, onOpen() {} }), /<iframe[^>]*youtube-nocookie\.com\/embed\/abc_123/);
  const directLink = directPanel({ video: linkOnly }, { picked: true, onOpen() {} });
  assert.match(directLink, /이 영상은 여기서 재생할 수 없습니다\./);
  assert.doesNotMatch(directLink, /<iframe|<img|동의하고/); // no remote images either
  assert.match(directPanel({ video: null }, { picked: true, onOpen() {} }), /공개된 공식 영상이 없습니다/);
});

test("a video switched off meanwhile (404) is gone; a 5xx is not (Codex N3)", () => {
  const panelWith = (error) => {
    const invalidated = [];
    const h = hooks();
    const load = loader({ ...leaves, react: h.react,
      "@tanstack/react-query": {
        useQuery: () => ({ data: undefined, isPending: false, isError: true, error: error(ApiError), refetch() {} }),
        useQueryClient: () => ({ invalidateQueries: (options) => invalidated.push(options) }),
      },
      "./queries": { matchVideoQuery: () => ({}) },
    });
    const { ApiError } = load("@/lib/api/errors"); // the panel's own module instance
    const html = h.render(load("@/features/match/MatchVideoPanel").MatchVideoPanel, { fixtureId: 1 }).html;
    return { html, invalidated };
  };
  const gone = panelWith((ApiError) => new ApiError(404, "not_found", "x"));
  assert.match(gone.html, /공개된 공식 영상이 없습니다/);
  assert.equal(gone.invalidated.length, 1);
  const failed = panelWith((ApiError) => new ApiError(503, "unavailable", "x"));
  assert.match(failed.html, /영상 정보를 불러오지 못했습니다/);
  assert.equal(failed.invalidated.length, 0);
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
  const props = { infoUpdatedAt: 1, onTab() {}, onTabReset() {} };
  const video = render({ ...props, info: opened, tab: "video" });
  assert.match(video, /VIDEO_PANEL/);
  assert.match(video, /role="tab"[^>]*>영상</);
  const timeline = render({ ...props, info: opened, tab: null });
  assert.match(timeline, /경기 기록을 불러오지 못했습니다/);
  assert.doesNotMatch(timeline, /VIDEO_PANEL/);
  const noVideo = render({ ...props, info: info("finished"), tab: "video" });
  assert.doesNotMatch(noVideo, /role="tab"/);
  // A dimmed video tab never opens its panel by address in the failure branch either.
  const dimmed = render({ ...props, info: { ...info("finished"), videoTabShown: true }, tab: "video" });
  assert.doesNotMatch(dimmed, /VIDEO_PANEL/);

  const { matchVideoQuery } = loader()("@/features/match/queries");
  const options = matchVideoQuery(1);
  assert.equal(options.staleTime, 60_000);
  assert.equal(options.refetchOnWindowFocus, true); // the app default is false (Codex R7)
});
