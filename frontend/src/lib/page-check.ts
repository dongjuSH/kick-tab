/** Address rules of the pages the proxy checks before rendering (SEO B, `src/proxy.ts`). */

import { DEFAULT_LEAGUE } from "@/features/standings/model";

const TEAM_ID = /^[1-9]\d{0,8}$/;
const MATCH_ID = /^[1-9]\d{0,17}$/;
const NUMBER = /^[1-9]\d{0,9}$/;

type Check = { kind: "team" | "match" | "standings"; query: Record<string, string> } | "not-found" | null;

/** What to ask the backend for this path, "not-found" for a malformed address, null = no check. */
export function pageCheck(pathname: string, search: URLSearchParams): Check {
  const team = /^\/teams\/([^/]+)\/?$/.exec(pathname);
  if (team) return TEAM_ID.test(team[1]) ? { kind: "team", query: { id: team[1] } } : "not-found";
  const match = /^\/matches\/([^/]+)\/?$/.exec(pathname);
  if (match) return MATCH_ID.test(match[1]) ? { kind: "match", query: { id: match[1] } } : "not-found";
  if (pathname === "/standings" || pathname === "/standings/") {
    // Read like the page does: the first value, an empty value is "not given".
    const query: Record<string, string> = {};
    for (const key of ["league", "season"] as const) {
      const value = search.get(key);
      if (value === null || value === "") continue;
      if (!NUMBER.test(value)) return "not-found";
      query[key] = value;
    }
    // No league is the Premier League page: it is checked as that league (Codex N1).
    query.league ??= String(DEFAULT_LEAGUE);
    return { kind: "standings", query };
  }
  return null;
}

export type PageVerdict = "ok" | "not-found" | "unavailable";

/**
 * The proxy's reading of a `/page-status` answer (Codex N2). Only the backend's own answers
 * count: 200 with `data.status: "ok"`, or 404·422 with its error envelope. Anything else — an
 * HTML page from a server in between, an unreadable body, another status — cannot tell
 * whether the page exists, so it is 503, never "exists" and never "not found".
 */
export function pageVerdict(status: number, body: unknown): PageVerdict {
  const envelope = body !== null && typeof body === "object" ? (body as Record<string, unknown>) : null;
  if (status === 200) {
    const data = envelope?.data as Record<string, unknown> | undefined;
    return data?.status === "ok" ? "ok" : "unavailable";
  }
  if (status === 404 || status === 422) {
    const error = envelope?.error as Record<string, unknown> | undefined;
    return typeof error?.code === "string" ? "not-found" : "unavailable";
  }
  return "unavailable";
}
