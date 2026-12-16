/* Operator page rules (review moderation, user decision 2026-12-15), on the real TS module. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";

const root = fileURLToPath(new URL("../src", import.meta.url));
function load(request) {
  const code = ts.transpileModule(fs.readFileSync(`${path.join(root, request)}.ts`, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const loaded = { exports: {} };
  const require = (name) => load(name.replace("@/", ""));
  vm.runInNewContext(`(function(module,exports,require){${code}\n})`, { Date, Intl })(loaded, loaded.exports, require);
  return loaded.exports;
}

const m = load("features/admin/model");
const outcome = (extra) => ({ step: null, joined: false, uncounted: null, restrictedUntil: null, closing: false, byHand: false, authorNickname: "작성자", notice: null, ...extra });

test("reasons are the six of the terms, the same labels as the server's", () => {
  const server = fs.readFileSync(new URL("../../backend/app/services/review_mail.py", import.meta.url), "utf8");
  for (const { value, label } of m.REASONS) assert.ok(server.includes(`"${value}": "${label}"`), value);
  assert.equal(m.REASONS.length, 6);
});

test("the dialog says what deleting will do, for every step", () => {
  const until = "2027-01-27T05:00:00Z";
  assert.equal(m.predictText(outcome({ step: 1 })), "삭제하면 되돌릴 수 없습니다. 이 회원의 확정 위반이 1회가 되며 경고 메일을 자동으로 보냅니다.");
  assert.match(m.predictText(outcome({ step: 2, restrictedUntil: until })), /2회가 되며 2027\.01\.27 14:00까지 작성·수정을 제한/);
  assert.match(m.predictText(outcome({ step: 4, closing: true })), /4회가 되며 작성·수정을 제한하고 해지 예고 메일/);
  assert.match(m.predictText(outcome({ step: 2, joined: true, restrictedUntil: until })), /한 번의 위반\(2회\)으로 묶이며/);
  for (const why of ["not_started", "before_start", "terms", "own", "notice_pending", "before_notice", "final"]) {
    assert.match(m.predictText(outcome({ uncounted: why })), /위반 횟수를 더하지 않고 메일도 보내지 않습니다\.( 삭제 사실과 사유는 운영자가 메일로 직접 알려야 합니다\.)?$/);
    assert.doesNotMatch(m.doneText(outcome({ uncounted: why })), /undefined/);
  }
  assert.match(m.doneText(outcome({ step: 2, restrictedUntil: until })), /^확정 위반 2회 · 7일 작성·수정 제한 적용\(2027\.01\.27 14:00까지\)\./);
  assert.match(m.doneText(outcome({ step: 4, closing: true })), /전달된 것을 확인한 날의 다음 날부터 7일이 모두 지나고/);
});

test("the operator is told when the notice is theirs to write", () => {
  const until = "2027-01-27T05:00:00Z";
  assert.match(m.predictText(outcome({ uncounted: "terms" })), /운영자가 메일로 직접 알려야 합니다\.$/);
  assert.match(m.doneText(outcome({ uncounted: "terms" })), /이 회원\(작성자\)에게는 .* 직접 알려 주세요\.$/);
  assert.doesNotMatch(m.doneText(outcome({ uncounted: "own" })), /직접 알려/);
  for (const step of [1, 2, 4]) {
    const extra = { step, byHand: true, restrictedUntil: step === 2 ? until : null };
    assert.doesNotMatch(m.predictText(outcome(extra)) + m.doneText(outcome(extra)), /자동으로 보냅니다|undefined|null/);
    assert.match(m.predictText(outcome(extra)), /운영자가 직접 보내야 합니다\.$/);
  }
  assert.match(m.predictText(outcome({ step: 2, byHand: true, restrictedUntil: until })), /2회가 되며 2027\.01\.27 14:00까지 작성·수정을 제한하고,/);
  assert.match(m.noticeText({ id: 12, state: "manual", step: 4 }), /notice-text 12의 .* ‘직접 보냄’/);
});

test("the due line appears for the last seven days, notices tell failed from unclear", () => {
  const due = "2027-02-19T05:00:00Z";
  const before = (days) => Date.parse(due) - days * 24 * 3600_000;
  assert.equal(m.dueText(due, before(8)), null);
  assert.equal(m.dueText(due, before(5)), "2027.02.19 14:00까지 · 5일 남음");
  assert.equal(m.dueText(due, before(0.5)), "2027.02.19 14:00까지 · 하루 안 남음");
  assert.equal(m.dueText(due, before(-1)), "2027.02.19 14:00까지 · 기한 지남");
  assert.equal(m.noticeText({ state: "failed", step: 1 }), "확정 위반 1회 · 경고 안내를 세 번 보내지 못했습니다.");
  assert.match(m.noticeText({ state: "unknown", step: 1 }), /기록이 없을 때만 ‘다시 보내기’/);
});
