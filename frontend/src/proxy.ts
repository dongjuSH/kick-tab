import { NextResponse, type NextRequest } from "next/server";
import { pageCheck, pageVerdict, type PageVerdict } from "@/lib/page-check";

/**
 * Page status before rendering (SEO B, guide §10.6). The rendered page streams after its
 * shell, so its status is fixed at 200 by then: a team, match or standings view that does not
 * exist must be answered here, before rendering starts.
 *
 * - An id that is not a positive number is 404 without asking the backend.
 * - The backend's `/page-status` applies the same rules as each page's own API: its own 404
 *   (error envelope) → the not-found page with 404; only its 200 with `status: "ok"` lets the
 *   page render (`pageVerdict`).
 * - A backend error, a timeout or no answer → a short "temporarily unavailable" page with 503,
 *   `Retry-After` and no caching, answered here (a rewrite to a prerendered page would keep
 *   that page's 200). A slow answer is never taken as "not found".
 * - People and crawlers get the same answer. Router prefetches are not checked (the visit
 *   itself is), so a list of links never turns into a burst of status reads.
 */
const STATUS_TIMEOUT_MS = 1_500;
const RETRY_AFTER_SECONDS = "60";
const STORED_ONLY_HEADER = "X-KickTab-Stored-Only";

/** Never routed: rewriting here renders the not-found page with 404. */
const NOT_FOUND_PATH = "/_kt/not-found";

/**
 * The site's own colours (globals.css light and dark tokens); no script, no outside file, so the
 * dark style follows the device setting only.
 */
const UNAVAILABLE_HTML = `<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>일시적으로 이용할 수 없음 | KickTab</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f8fafc;color:#0f172a;font-family:system-ui,-apple-system,"Apple SD Gothic Neo","Malgun Gothic",sans-serif}
main{max-width:420px;padding:32px 24px;text-align:center}h1{font-size:20px;margin:0 0 8px}p{margin:0 0 24px;color:#334155;font-size:15px;line-height:1.5}
a{display:inline-block;margin:4px;padding:10px 16px;border:1px solid #e2e8f0;border-radius:8px;background:#fff;color:#0f172a;text-decoration:none;font-size:15px}
@media (prefers-color-scheme:dark){:root{color-scheme:dark}body{background:#0a0a0a;color:#fff}p{color:#d4d4d4}a{border-color:#333;background:#171717;color:#fff}}</style>
</head><body><main><h1>잠시 페이지를 불러올 수 없습니다</h1><p>일시적인 오류입니다. 잠시 후 다시 시도해 주세요.</p>
<a href="">다시 시도</a><a href="/">경기 일정으로 이동</a></main></body></html>`;

function backendOrigin(): string {
  return (process.env.BACKEND_ORIGIN ?? "http://localhost:8000").replace(/\/+$/, "");
}

/** The backend's answer, body included, within one time limit (Codex N2). */
async function backendVerdict(kind: string, query: Record<string, string>): Promise<PageVerdict> {
  const url = `${backendOrigin()}/api/v1/page-status?${new URLSearchParams({ kind, ...query })}`;
  try {
    const response = await fetch(url, {
      headers: { Accept: "application/json", [STORED_ONLY_HEADER]: "1" },
      cache: "no-store",
      signal: AbortSignal.timeout(STATUS_TIMEOUT_MS),
    });
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      // A body that is not JSON (or stops arriving) cannot answer: left as null → 503.
    }
    return pageVerdict(response.status, body);
  } catch {
    return "unavailable";
  }
}

function notFound(request: NextRequest) {
  return NextResponse.rewrite(new URL(NOT_FOUND_PATH, request.url), { status: 404 });
}

function unavailable() {
  return new NextResponse(UNAVAILABLE_HTML, {
    status: 503,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Retry-After": RETRY_AFTER_SECONDS,
      "Cache-Control": "no-store",
    },
  });
}

export async function proxy(request: NextRequest) {
  const check = pageCheck(request.nextUrl.pathname, request.nextUrl.searchParams);
  if (check === null) return NextResponse.next();
  if (check === "not-found") return notFound(request);
  const verdict = await backendVerdict(check.kind, check.query);
  if (verdict === "ok") return NextResponse.next();
  // 422: a value the API cannot take (an id beyond its range) is no page either.
  if (verdict === "not-found") return notFound(request);
  return unavailable();
}

// Router prefetches (`next-router-prefetch` header) are left out by the matcher, so a list of
// links never turns into a burst of status reads; the visit itself is checked.
// Matcher values must be literals: Next reads them at build time.
export const config = {
  matcher: [
    { source: "/teams/:id", missing: [{ type: "header", key: "next-router-prefetch" }] },
    { source: "/matches/:id", missing: [{ type: "header", key: "next-router-prefetch" }] },
    { source: "/standings", missing: [{ type: "header", key: "next-router-prefetch" }] },
  ],
};
