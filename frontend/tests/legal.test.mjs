/* 10 deploy step 4: the legal pages render content/legal texts through a small Markdown
 * parser. Run it on the real documents so a draft edit that the parser cannot read fails here. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";

const src = fileURLToPath(new URL("../src/features/legal/", import.meta.url));
const docs = fileURLToPath(new URL("../content/legal/", import.meta.url));

function load(name) {
  const code = ts.transpileModule(fs.readFileSync(path.join(src, name), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const loaded = { exports: {} };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, {})(() => ({}), loaded, loaded.exports);
  return loaded.exports;
}

const { parseLegalMarkdown, parseLegalInline } = load("markdown.ts");
const documents = load("documents.ts").LEGAL_DOCUMENTS;
const read = (file) => fs.readFileSync(path.join(docs, file), "utf8");
const plain = (value) => JSON.parse(JSON.stringify(value));

test("every legal document source exists and leaves out the title and editor notes", () => {
  for (const { source } of Object.values(documents)) {
    const blocks = plain(parseLegalMarkdown(read(source)));
    assert.ok(blocks.length > 3, source);
    const text = JSON.stringify(blocks);
    assert.ok(!text.includes("법률 검토본이 아닙니다"), `${source}: editor note leaked`);
    assert.ok(!text.includes("(초안 · draft)"), `${source}: markdown title leaked`);
  }
});

test("privacy policy: articles, the six-column transfer table and ordered lists", () => {
  const blocks = plain(parseLegalMarkdown(read("privacy-policy.md")));
  const headings = blocks.filter((b) => b.type === "heading").map((b) => b.text);
  assert.equal(headings[0], "제1조 개인정보의 처리 목적");
  assert.ok(headings.includes("제13조 시행일 및 변경 이력"));
  const transfer = blocks.find((b) => b.type === "table" && b.head[0] === "받는 자");
  assert.equal(transfer.head.length, 6);
  assert.ok(transfer.rows.every((row) => row.length === 6));
  assert.ok(transfer.rows.some((row) => row[0].includes("Plus Five Five")));
  const purposes = blocks.find((b) => b.type === "list");
  assert.equal(purposes.ordered, true);
  assert.equal(purposes.items.length, 4);
});

test("terms: nested bullet items stay under their numbered item", () => {
  const blocks = plain(parseLegalMarkdown(read("terms-of-service.md")));
  const article5 = blocks.findIndex((b) => b.type === "heading" && b.text === "제5조 서비스의 내용");
  const list = blocks[article5 + 1];
  assert.equal(list.type, "list");
  assert.equal(list.items.length, 6); // 6: the video tab (2026-12-22)
  assert.equal(list.items[0].children.ordered, false);
  assert.equal(list.items[0].children.items.length, 7);
  assert.match(list.items[1].text, /^경기·순위·팀 데이터/);
});

test("inline marks: bold, code and links without trailing punctuation", () => {
  assert.deepEqual(plain(parseLegalInline("**처리 근거:** `kt_access` 보기 https://example.com/a.")), [
    { type: "strong", text: "처리 근거:" },
    { type: "text", text: " " },
    { type: "code", text: "kt_access" },
    { type: "text", text: " 보기 " },
    { type: "link", href: "https://example.com/a" },
    { type: "text", text: "." },
  ]);
});
