/* Post-launch ⑤: match-day calendar arithmetic and the date bar's drawing window, run on the
 * real TS modules with Node's test runner. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";

const root = fileURLToPath(new URL("../src", import.meta.url));
function load(file) {
  const code = ts.transpileModule(fs.readFileSync(path.join(root, file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const loaded = { exports: {} };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, { Date })(
    () => ({}), loaded, loaded.exports,
  );
  return loaded.exports;
}

const calendar = load("features/schedule/calendar.ts");
const model = load("features/schedule/model.ts");
const plain = (value) => JSON.parse(JSON.stringify(value));

test("calendar months are Sunday-first weeks with empty cells outside the month", () => {
  const weeks = plain(calendar.monthWeeks("2026-11"));
  // 2026-11-01 is a Sunday, 30 days: five weeks, the last one ending on Monday 11-30.
  assert.equal(weeks.length, 5);
  assert.deepEqual(weeks[0], ["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-07"]);
  assert.deepEqual(weeks[4], ["2026-11-29", "2026-11-30", null, null, null, null, null]);
  const december = plain(calendar.monthWeeks("2026-12"));
  assert.deepEqual(december[0].slice(0, 3), [null, null, "2026-12-01"]); // Tuesday start
  assert.ok(december.every((week) => week.length === 7));
});

test("calendar day and month steps cross months and years without a time zone shift", () => {
  assert.equal(calendar.addDays("2026-12-31", 1), "2027-01-01");
  assert.equal(calendar.addDays("2027-03-01", -1), "2027-02-28");
  assert.equal(calendar.addMonths("2027-01-31", 1), "2027-02-28");
  assert.equal(calendar.addMonths("2026-12-15", 1), "2027-01-15");
  assert.equal(calendar.addMonths("2027-01-15", -1), "2026-12-15");
  assert.equal(calendar.clampDate("2026-11-20", "2026-12-03", "2027-05-31"), "2026-12-03");
  assert.equal(calendar.clampDate("2027-06-02", "2026-12-03", "2027-05-31"), "2027-05-31");
});

test("calendar opens on the selected day, else today, else the next match day, inside the period", () => {
  const pick = ["2026-12-03", "2026-12-05", "2026-12-08", "2027-05-31"];
  const open = (selected, today) => calendar.calendarStart("2026-12-03", "2027-05-31", selected, today, pick);
  assert.equal(open("2027-05-31", "2026-12-06"), "2027-05-31"); // season's last match day
  assert.equal(open(null, "2026-12-06"), "2026-12-06");
  assert.equal(open(null, "2026-12-01"), "2026-12-03"); // today before the period
  assert.equal(open("2025-01-01", "2027-07-01"), "2026-12-03"); // nothing inside but the first day
});

test("the date bar draws buttons only near the view and around the kept dates", () => {
  const dates = Array.from({ length: 105 }, (_, n) => calendar.addDays("2026-12-03", n));
  const drawn = model.drawnDates(dates, 3, [dates[3], dates[2], null]);
  // Around the opening position: the 12 dates before the view are clipped at the start.
  assert.ok(drawn.has(dates[0]) && drawn.has(dates[26]) && !drawn.has(dates[27]));
  assert.equal(drawn.size, 27);
  // A day picked far away on the calendar (the season's last) and a focused date keep a button
  // with its neighbours, so the pressed state and keyboard moves always have one to land on.
  const far = model.drawnDates(dates, 3, [dates[104], null, dates[60]]);
  for (const index of [103, 104, 59, 60, 61]) assert.ok(far.has(dates[index]), `date ${index}`);
  assert.ok(!far.has(dates[80]));
  // Scrolled to the end: the last dates are drawn.
  const end = model.drawnDates(dates, 95, []);
  assert.ok(end.has(dates[104]) && end.has(dates[83]) && !end.has(dates[82]));
});
