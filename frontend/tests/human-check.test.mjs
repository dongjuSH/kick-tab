import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

// Run the real hook with controlled effects, script delivery and time; no vendor requests.
function humanCheck(width = 254) {
  const slots = [];
  const scripts = [];
  const timers = new Map();
  const widgets = new Map();
  let cursor = 0, effects = [], now = 0, timerId = 0, widgetId = 0, renders = 0;
  const same = (a, b) => a && b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
  const react = {
    useState(initial) {
      const i = cursor++;
      slots[i] ??= { value: initial, set: (value) => { slots[i].value = value; } };
      return [slots[i].value, slots[i].set];
    },
    useRef(initial) { return slots[cursor++] ??= { current: initial }; },
    useCallback(fn, deps) {
      const i = cursor++;
      if (!same(slots[i]?.deps, deps)) slots[i] = { fn, deps };
      return slots[i].fn;
    },
    useEffect(fn, deps) {
      const i = cursor++;
      if (!same(slots[i]?.deps, deps)) effects.push(() => {
        slots[i]?.cleanup?.();
        slots[i] = { deps, cleanup: fn() };
      });
    },
  };
  const window = {};
  const document = {
    createElement: () => ({ removed: false, remove() { this.removed = true; } }),
    head: { appendChild: (script) => scripts.push(script) },
  };
  const loaded = { exports: {} };
  const source = fs.readFileSync(new URL("../src/features/auth/useHumanCheck.ts", import.meta.url), "utf8");
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, {
    window, document, process: { env: { NEXT_PUBLIC_TURNSTILE_SITE_KEY: "review-fake" } },
    setTimeout(fn, ms) { const id = ++timerId; timers.set(id, { at: now + ms, fn }); return id; },
    clearTimeout(id) { timers.delete(id); },
  })(() => react, loaded, loaded.exports);
  const render = () => {
    cursor = 0; effects = [];
    const value = loaded.exports.useHumanCheck("code_signup");
    effects.forEach((fn) => fn());
    return value;
  };
  render().attach({ parentElement: { clientWidth: width }, clientWidth: width });
  const check = render();
  const api = {
    render(container, options) {
      const id = `widget-${++widgetId}`; renders++;
      widgets.set(id, options);
      return id;
    },
    remove(id) { widgets.delete(id); },
  };
  const advance = (ms) => {
    const end = now + ms;
    for (;;) {
      const next = [...timers].sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
      if (!next || next[1].at > end) break;
      now = next[1].at; timers.delete(next[0]); next[1].fn();
    }
    now = end;
  };
  return {
    check, scripts, window, api, widgets, advance,
    loadScript(index = 0) {
      window.turnstile = api;
      const callback = new URL(scripts[index].src).searchParams.get("onload");
      window[callback]?.();
      scripts[index].onload();
    },
    get renders() { return renders; },
    get timerCount() { return timers.size; },
    unmount() { slots.forEach((slot) => slot?.cleanup?.()); },
  };
}
const flush = async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); };
const outcome = (promise) => promise.then((token) => ({ token }), (error) => ({ error }));

test("human check stays lazy, sizes the widget and removes it after each token", async () => {
  for (const [width, size] of [[254, "compact"], [309, "flexible"]]) {
    const h = humanCheck(width);
    assert.equal(h.scripts.length, 0);
    const result = outcome(h.check.getToken());
    assert.equal(h.scripts.length, 1);
    h.loadScript(); await flush();
    const widget = [...h.widgets.values()][0];
    assert.equal(widget.size, size);
    widget.callback("fake-token");
    assert.equal((await result).token, "fake-token");
    h.advance(0); assert.equal(h.widgets.size, 0); assert.equal(h.timerCount, 0);
  }
});

test("a script without the widget API fails and a later press loads a fresh script", async () => {
  const h = humanCheck(), first = outcome(h.check.getToken());
  h.scripts[0].onload(); await flush();
  assert.equal((await first).error.name, "Error");
  const second = outcome(h.check.getToken());
  assert.equal(h.scripts.length, 2);
  h.loadScript(1); await flush();
  [...h.widgets.values()][0].callback("fresh");
  assert.equal((await second).token, "fresh"); h.advance(0);
});

test("a stalled script times out and retry does not reuse the stalled load", async () => {
  const h = humanCheck(), first = outcome(h.check.getToken());
  h.advance(120000); await flush(); assert.ok((await first).error);
  const second = outcome(h.check.getToken());
  assert.equal(h.scripts.length, 2);
  assert.notEqual(h.scripts[0].src, h.scripts[1].src);
  h.loadScript(1); await flush();
  [...h.widgets.values()][0].callback("retry-token");
  assert.equal((await second).token, "retry-token"); h.advance(0);
});

test("a stalled widget times out, is removed and can be checked again", async () => {
  const h = humanCheck(); h.window.turnstile = h.api;
  const first = outcome(h.check.getToken()); await flush();
  h.advance(120000); assert.ok((await first).error); assert.equal(h.widgets.size, 0);
  const second = outcome(h.check.getToken()); await flush();
  [...h.widgets.values()][0].callback("again");
  assert.equal((await second).token, "again"); h.advance(0);
});

test("leaving during script loading cancels the check and ignores the late script", async () => {
  const h = humanCheck(), result = outcome(h.check.getToken()); h.unmount();
  h.loadScript(); await flush();
  assert.equal(h.renders, 0); assert.ok((await result).error);
  h.advance(0); assert.equal(h.timerCount, 0);
});

test("leaving an active check removes the widget and clears its waiting timer", async () => {
  const h = humanCheck(); h.window.turnstile = h.api;
  const result = outcome(h.check.getToken()); await flush();
  h.unmount(); h.advance(0);
  assert.equal(h.widgets.size, 0); assert.equal(h.timerCount, 0); assert.ok((await result).error);
});

test("an old callback cannot remove or settle a later check", async () => {
  const h = humanCheck(); h.window.turnstile = h.api;
  const first = outcome(h.check.getToken()); await flush();
  const old = [...h.widgets.values()][0];
  const second = outcome(h.check.getToken()); await flush();
  old.callback("old"); h.advance(0);
  assert.equal(h.widgets.size, 1); assert.ok((await first).error);
  [...h.widgets.values()][0].callback("current");
  assert.equal((await second).token, "current"); h.advance(0);
});
