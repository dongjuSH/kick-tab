import { readFile } from "node:fs/promises";
import path from "node:path";
import { notFound } from "next/navigation";
import type { ReactNode } from "react";
import { cx } from "@/components/ui/cx";
import { LEGAL_DOCUMENTS, type LegalDocumentId } from "./documents";
import { parseLegalInline, parseLegalMarkdown, type LegalBlock } from "./markdown";

/** Reads `content/legal/<source>` once per build (public texts only; `docs/` stays off the server). */
async function loadBlocks(source: string): Promise<LegalBlock[]> {
  "use cache";
  const file = path.join(process.cwd(), "content", "legal", source);
  return parseLegalMarkdown(await readFile(file, "utf8"));
}

function Inline({ text }: { text: string }) {
  return parseLegalInline(text).map((part, index) => {
    switch (part.type) {
      case "strong":
        return (
          <strong key={index} className="font-bold text-fg">
            {part.text}
          </strong>
        );
      case "code":
        return (
          <code key={index} className="rounded-badge bg-subtle px-1 text-small">
            {part.text}
          </code>
        );
      case "link":
        return (
          <a
            key={index}
            href={part.href}
            target="_blank"
            rel="noopener noreferrer"
            className="break-all text-action underline"
          >
            {part.href}
          </a>
        );
      default:
        return part.text;
    }
  });
}

function List({ block, nested = false }: { block: Extract<LegalBlock, { type: "list" }>; nested?: boolean }) {
  const Tag = block.ordered ? "ol" : "ul";
  return (
    <Tag
      className={cx(
        "flex flex-col gap-1.5 pl-5",
        block.ordered ? "list-decimal" : "list-disc",
        nested && "mt-1.5",
      )}
    >
      {block.items.map((item, index) => (
        <li key={index}>
          <Inline text={item.text} />
          {item.children?.type === "list" ? <List block={item.children} nested /> : null}
        </li>
      ))}
    </Tag>
  );
}

/** The article a block belongs to (nearest `##` above it), naming scrollable tables. */
function sectionOf(blocks: LegalBlock[], index: number, fallback: string): string {
  for (let i = index; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.type === "heading" && block.level === 2) return block.text;
  }
  return fallback;
}

function articleId(text: string): string | undefined {
  const article = /^제(\d+)조/.exec(text);
  return article ? `article-${article[1]}` : undefined;
}

function Block({ block, section }: { block: LegalBlock; section: string }): ReactNode {
  switch (block.type) {
    case "heading":
      return block.level === 2 ? (
        // "제6조 ..." -> id "article-6": other screens link straight to an article (video consent).
        <h2 id={articleId(block.text)} className="mt-4 scroll-mt-24 text-lead font-bold text-fg lg:text-subtitle">
          {block.text}
        </h2>
      ) : (
        <h3 className="mt-2 text-body font-bold text-fg">{block.text}</h3>
      );
    case "paragraph":
      return (
        <p>
          <Inline text={block.text} />
        </p>
      );
    case "list":
      return <List block={block} />;
    case "table":
      return (
        // Wide tables (the six-column transfer table) scroll inside their own box on phones.
        <div className="overflow-x-auto" role="region" aria-label={`${section} 표`} tabIndex={0}>
          <table className={cx("w-full border-collapse text-small", block.head.length > 3 && "min-w-[760px]")}>
            <thead>
              <tr>
                {block.head.map((cell, index) => (
                  <th key={index} scope="col" className="border border-line bg-subtle px-2 py-1.5 text-left font-bold text-fg">
                    <Inline text={cell} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, index) => (
                    <td key={index} className="border border-line px-2 py-1.5 align-top">
                      <Inline text={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
  }
}

/**
 * A terms/privacy page (P-12, 10 deploy step 4). No Figma frame exists for these documents,
 * so the page uses the shared text tokens on a reading-width column. Unpublished documents
 * are drafts: shown with a notice in development and 404 in production builds.
 */
export async function LegalPage({ document }: { document: LegalDocumentId }) {
  const { title, published, source } = LEGAL_DOCUMENTS[document];
  if (!published && process.env.NODE_ENV === "production") notFound();
  const blocks = await loadBlocks(source);
  return (
    <div className="kt-container kt-page-y flex-1">
      <article className="mx-auto flex max-w-[800px] flex-col gap-3 text-body text-fg-secondary">
        <h1 className="text-title font-bold text-fg lg:text-heading">{title}</h1>
        {published ? null : (
          <p role="note" className="rounded-control bg-warning-bg p-3 text-small text-warning">
            공개 전 초안입니다. 개발 환경에서만 보이며, 배포 환경에서는 공개 설정 전까지 열리지 않습니다.
          </p>
        )}
        {blocks.map((block, index) => (
          <Block key={index} block={block} section={sectionOf(blocks, index, title)} />
        ))}
      </article>
    </div>
  );
}
