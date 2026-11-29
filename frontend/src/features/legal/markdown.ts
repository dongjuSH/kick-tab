/**
 * The small Markdown subset the legal texts in `frontend/content/legal/` use, turned into plain blocks
 * for the public pages (10 deploy, step 4). The `# ` title and `>` editor notes are left out:
 * the page title comes from `documents.ts` and notes are for the team only.
 */
export type LegalBlock =
  | { type: "heading"; level: 2 | 3; text: string }
  | { type: "paragraph"; text: string }
  | { type: "list"; ordered: boolean; items: LegalListItem[] }
  | { type: "table"; head: string[]; rows: string[][] };

export type LegalListItem = { text: string; children: LegalBlock | null };

const LIST_ITEM = /^( *)(\d+\.|-) (.*)$/;
const HEADING = /^(#{2,3}) (.+)$/;

function isSpecial(line: string): boolean {
  return line.startsWith("#") || line.startsWith(">") || line.startsWith("|") || LIST_ITEM.test(line);
}

function tableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());
}

function parseList(lines: string[], start: number): [LegalBlock, number] {
  const first = LIST_ITEM.exec(lines[start])!;
  const indent = first[1].length;
  const ordered = first[2] !== "-";
  const items: LegalListItem[] = [];
  let i = start;
  while (i < lines.length) {
    const match = LIST_ITEM.exec(lines[i]);
    if (!match || match[1].length < indent) break;
    if (match[1].length > indent) {
      // A deeper item right after an item belongs to that item.
      const [child, next] = parseList(lines, i);
      if (items.length > 0) items[items.length - 1].children = child;
      i = next;
      continue;
    }
    items.push({ text: match[3].trim(), children: null });
    i += 1;
  }
  return [{ type: "list", ordered, items }, i];
}

export function parseLegalMarkdown(source: string): LegalBlock[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: LegalBlock[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim() || line.startsWith("# ") || line.startsWith(">")) {
      i += 1;
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ type: "heading", level: heading[1].length as 2 | 3, text: heading[2].trim() });
      i += 1;
      continue;
    }
    if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        rows.push(tableCells(lines[i]));
        i += 1;
      }
      const [head, , ...body] = rows; // the second row is the `| --- |` separator
      blocks.push({ type: "table", head, rows: body });
      continue;
    }
    if (LIST_ITEM.test(line)) {
      const [list, next] = parseList(lines, i);
      blocks.push(list);
      i = next;
      continue;
    }
    const text: string[] = [];
    while (i < lines.length && lines[i].trim() && !isSpecial(lines[i])) {
      text.push(lines[i].trim());
      i += 1;
    }
    blocks.push({ type: "paragraph", text: text.join(" ") });
  }
  return blocks;
}

export type LegalInline =
  | { type: "text"; text: string }
  | { type: "strong"; text: string }
  | { type: "code"; text: string }
  | { type: "link"; href: string };

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|https?:\/\/[^\s|)]+)/g;

/** Bold, inline code and bare https links — the only inline marks the drafts use. */
export function parseLegalInline(text: string): LegalInline[] {
  const parts: LegalInline[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const index = match.index ?? 0;
    if (index > last) parts.push({ type: "text", text: text.slice(last, index) });
    let token = match[0];
    if (token.startsWith("**")) parts.push({ type: "strong", text: token.slice(2, -2) });
    else if (token.startsWith("`")) parts.push({ type: "code", text: token.slice(1, -1) });
    else {
      token = token.replace(/[.,]+$/, ""); // sentence punctuation after a link stays text
      parts.push({ type: "link", href: token });
    }
    last = index + token.length;
  }
  if (last < text.length) parts.push({ type: "text", text: text.slice(last) });
  return parts;
}
