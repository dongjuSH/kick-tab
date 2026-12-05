/** URL conditions that were given but cannot be used (never replaced by "all" or page 1). */
export type InvalidCondition = "q" | "player" | "page";

const SEARCH_MAX = 40;
const ID_MAX = 2_147_483_647;

export interface ImageCreditsParams {
  q: string | null;
  player: number | null;
  page: number;
  invalid: InvalidCondition[];
}

/** A positive integer, null when the parameter is absent or empty, NaN when unreadable. */
function positive(value: string | null): number | null {
  if (value === null || value === "") return null;
  return /^[1-9]\d{0,9}$/.test(value) ? Number(value) : Number.NaN;
}

/**
 * How `/image-credits` reads its URL — the screen (`useImageCreditsParams`) and the page
 * metadata (SEO C) alike.
 */
export function parseImageCreditsUrl(get: (key: string) => string | null): ImageCreditsParams {
  const q = (get("q") ?? "").trim();
  const rawPlayer = positive(get("player"));
  const player = rawPlayer !== null && rawPlayer > ID_MAX ? Number.NaN : rawPlayer;
  const page = positive(get("page"));
  const invalid: InvalidCondition[] = [];
  if (q.length > SEARCH_MAX) invalid.push("q");
  if (Number.isNaN(player)) invalid.push("player");
  if (Number.isNaN(page)) invalid.push("page");
  return {
    q: q && q.length <= SEARCH_MAX ? q : null,
    player: player === null || Number.isNaN(player) ? null : player,
    page: page === null || Number.isNaN(page) ? 1 : page,
    invalid,
  };
}
