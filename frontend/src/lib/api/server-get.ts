import { cache } from "react";
import { ApiError, toApiError } from "./errors";

/**
 * Server render reads (SEO B, guide §10.6). Only public GETs, sent straight to the backend
 * without cookies or sign-in headers, with `X-KickTab-Stored-Only: 1` so the backend answers
 * from stored data and never asks the provider while a page renders (a crawler visit must not
 * spend the API-Football budget). Not cached: every request reads the current stored data.
 * A slow or unreachable backend ends the read as 503, shown as that area's error.
 *
 * One read per address per page render (SEO C, Codex design review): the page metadata and the
 * page body ask for the same stored data (a team, the seasons, the competition names), so the
 * answer — or its failure — is shared through React `cache` for the rest of that request. The
 * key is the address alone; the caller's abort signal is not passed on (a server prefetch is
 * never cancelled, and the read keeps its own time limit).
 */
export const STORED_ONLY_HEADER = "X-KickTab-Stored-Only";
export const SERVER_READ_TIMEOUT_MS = 3_000;

/** This request's own limit for all its reads together (`limitServerReads`); none by default. */
const readLimit = cache((): { signal: AbortSignal | null } => ({ signal: null }));

/**
 * Ends every stored-data read of this request within `ms` from now, reads made one after another
 * included: one still running then fails like a slow backend (503, that area's error; the browser
 * asks again once the page is open), and one not yet sent is never sent. The reads must really
 * end — Next sends the data the page starts from only after the last one, so merely not waiting
 * would leave the page dead until then. One timer, not a deadline on the server's clock, which can
 * be set back meanwhile (Codex N1). Call it after `connection()`, never while prerendering.
 */
export function limitServerReads(ms: number): void {
  readLimit().signal = AbortSignal.timeout(ms);
}

/** Not the reader's connection: the server could not get the backend's answer in time. */
function unavailable(): ApiError {
  return new ApiError(503, "UPSTREAM_UNAVAILABLE", "일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.");
}

export function serverGet<T>(url: string, method: string): Promise<T> {
  if (method !== "GET") return Promise.reject(new ApiError(0, "INVALID_REQUEST", "서버 렌더링은 조회만 합니다."));
  return readOnce(url) as Promise<T>;
}

const readOnce = cache(read);

async function read(url: string): Promise<unknown> {
  const limit = readLimit().signal;
  if (limit?.aborted) throw unavailable();
  let response: Response;
  try {
    response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json", [STORED_ONLY_HEADER]: "1" },
      cache: "no-store",
      credentials: "omit",
      signal: limit ?? AbortSignal.timeout(SERVER_READ_TIMEOUT_MS),
    });
  } catch {
    throw unavailable();
  }
  // The body can also stop arriving: a time-out or a cut connection while reading it is the
  // backend not answering (503), not an answer we could not read — for error answers too, so
  // a cut 404 never reads as "no such team" (Codex N3). The body is read whole first and only
  // then turned into data or an error.
  let text: string;
  try {
    text = await response.text();
  } catch {
    throw unavailable();
  }
  if (!response.ok) {
    throw await toApiError(new Response(text, { status: response.status, headers: response.headers }));
  }
  try {
    return JSON.parse(text);
  } catch {
    throw new ApiError(response.status, "INVALID_RESPONSE", "응답을 해석하지 못했습니다.");
  }
}
