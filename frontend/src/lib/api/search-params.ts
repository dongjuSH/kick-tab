/** `searchParams` of a server page (SEO B). */
export type SearchParams = Record<string, string | string[] | undefined>;

/** The value `useSearchParams().get(key)` gives in the browser: the first one, or null. */
export function firstParam(params: SearchParams, key: string): string | null {
  const value = params[key];
  return Array.isArray(value) ? (value[0] ?? null) : (value ?? null);
}
