/* 10 deploy: GA4 menu events. Run the real module with a fake gtag; no vendor requests. */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

function load(window, env = {}) {
  const code = ts.transpileModule(fs.readFileSync(new URL("../src/lib/analytics.ts", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const loaded = { exports: {} };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, { window, process: { env } })(() => ({}), loaded, loaded.exports);
  return loaded.exports;
}

test("a menu press sends one menu_click event with the item and the menu", () => {
  const calls = [];
  const analytics = load({ gtag: (...args) => calls.push(args) }, { NEXT_PUBLIC_GA_MEASUREMENT_ID: "G-TEST" });
  assert.equal(analytics.GA_MEASUREMENT_ID, "G-TEST");
  analytics.trackMenuClick("리그 순위", "mobile");
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    ["event", "menu_click", { menu_label: "리그 순위", menu_location: "mobile" }],
  ]);
});

test("without the Google tag (local, blocked or not loaded yet) a menu press does nothing", () => {
  const analytics = load({});
  assert.equal(analytics.GA_MEASUREMENT_ID, "");
  assert.doesNotThrow(() => analytics.trackMenuClick("팀 탐색", "header"));
});
