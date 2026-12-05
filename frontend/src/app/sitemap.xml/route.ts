import { connection } from "next/server";
import { STORED_ONLY_HEADER } from "@/lib/api/server-get";
import { sitemapCache } from "@/lib/seo/sitemap";

/** The list read takes longer than a page read (all tables at once): its own limit. */
const SITEMAP_READ_TIMEOUT_MS = 10_000;

/** The backend's answer as sent; `sitemapCache` checks that it is the list. */
async function load(): Promise<unknown> {
  const origin = (process.env.BACKEND_ORIGIN ?? "http://localhost:8000").replace(/\/+$/, "");
  const response = await fetch(`${origin}/api/v1/sitemap`, {
    headers: { Accept: "application/json", [STORED_ONLY_HEADER]: "1" },
    cache: "no-store",
    signal: AbortSignal.timeout(SITEMAP_READ_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`sitemap list ${response.status}`);
  return response.json();
}

const sitemap = sitemapCache(load);

/**
 * `/sitemap.xml` (SEO C). Made on request from stored data and kept for an hour; when the list
 * cannot be read and none was kept, 503 with Retry-After — never an empty sitemap as 200.
 */
export async function GET() {
  await connection();
  const copy = await sitemap();
  if (copy === null) {
    return new Response("일시적으로 사이트맵을 만들 수 없습니다.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8", "Retry-After": "60", "Cache-Control": "no-store" },
    });
  }
  return new Response(copy.xml, {
    headers: { "Content-Type": "application/xml; charset=utf-8", "Cache-Control": `public, max-age=${copy.maxAge}` },
  });
}
