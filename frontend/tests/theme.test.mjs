/* Chat 01 §3.2 ②: the light/dark script that runs in <head> before the first paint, run as the
 * browser would run it (stored choice, device setting, unreadable storage, live changes). */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

const source = fs.readFileSync(new URL("../src/lib/theme-script.ts", import.meta.url), "utf8");
const exports = {};
vm.runInNewContext(
  ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } })
    .outputText,
  { exports },
);
const { THEME_SCRIPT, THEME_STORAGE_KEY } = exports;

/** A page with a device setting and a storage; returns its root and hooks to change things. */
function page({ stored = null, deviceDark = false, storageThrows = false } = {}) {
  const store = new Map(stored === null ? [] : [[THEME_STORAGE_KEY, stored]]);
  const media = { matches: deviceDark, listeners: [] };
  const windowListeners = {};
  const root = { dataset: {} };
  const context = {
    document: { documentElement: root },
    localStorage: {
      getItem(key) {
        if (storageThrows) throw new Error("blocked");
        return store.has(key) ? store.get(key) : null;
      },
    },
    matchMedia: (query) => {
      assert.equal(query, "(prefers-color-scheme: dark)");
      return { get matches() { return media.matches; }, addEventListener: (_, fn) => media.listeners.push(fn) };
    },
    addEventListener: (type, fn) => { windowListeners[type] = fn; },
  };
  vm.runInNewContext(THEME_SCRIPT, context);
  return {
    root,
    setDevice(dark) { media.matches = dark; media.listeners.forEach((fn) => fn()); },
    setStored(value) { store.set(THEME_STORAGE_KEY, value); windowListeners.storage?.({ key: THEME_STORAGE_KEY }); },
    clearStorage() { store.clear(); windowListeners.storage?.({ key: null }); },
  };
}

test("first visit follows the device setting", () => {
  assert.equal(page({ deviceDark: true }).root.dataset.theme, "dark");
  assert.equal(page({ deviceDark: false }).root.dataset.theme, "light");
});

test("a stored choice wins over the device setting", () => {
  assert.equal(page({ stored: "light", deviceDark: true }).root.dataset.theme, "light");
  assert.equal(page({ stored: "dark", deviceDark: false }).root.dataset.theme, "dark");
});

test("an unreadable or unknown stored value falls back to the device setting", () => {
  assert.equal(page({ storageThrows: true, deviceDark: true }).root.dataset.theme, "dark");
  assert.equal(page({ stored: "blue", deviceDark: true }).root.dataset.theme, "dark");
});

test("a device change is followed only while nothing is stored", () => {
  const free = page({ deviceDark: false });
  free.setDevice(true);
  assert.equal(free.root.dataset.theme, "dark");
  const chosen = page({ stored: "light", deviceDark: false });
  chosen.setDevice(true);
  assert.equal(chosen.root.dataset.theme, "light");
});

test("a choice made in another tab is applied", () => {
  const p = page({ deviceDark: false });
  p.setStored("dark");
  assert.equal(p.root.dataset.theme, "dark");
});

test("another tab clearing its storage returns to the device setting (Codex N3)", () => {
  const p = page({ stored: "dark", deviceDark: false });
  assert.equal(p.root.dataset.theme, "dark");
  p.clearStorage();
  assert.equal(p.root.dataset.theme, "light");
});
