import type { Metadata } from "next";

/**
 * Page metadata (SEO C, guide §10.6). Every page states its own title, description, canonical
 * and indexing through `pageMetadata`, so the shared-link title (Open Graph, Twitter) is always
 * the page's own final title and nothing is inherited by accident: the root layout sets no
 * canonical, so a page that cannot tell its canonical has none (never the main page's).
 */
export const SITE_ORIGIN = "https://kicktab.app";
export const BRAND = "킥탭";
export const SITE_NAME = "KickTab(킥탭)";
export const HOME_TITLE = "KickTab(킥탭) — 해외 축구 일정·결과·순위";
export const HOME_DESCRIPTION =
  "킥탭(KickTab)에서 프리미어리그·라리가·세리에 A·분데스리가·리그 1과 UEFA 대회의 경기 일정·결과·순위·뉴스를 확인하세요.";
export const DEFAULT_DESCRIPTION = "해외 축구 경기 일정·결과·순위·뉴스를 킥탭에서 한 곳에서 확인하세요.";

/**
 * The shared-link image (app/opengraph-image.png, 1200×630, alt as opengraph-image.alt.txt).
 * A page that sets its own Open Graph replaces the layout's, file image included, so every
 * page names it again.
 */
const SHARE_IMAGE = { url: "/opengraph-image.png", width: 1200, height: 630, alt: "KickTab - 해외 축구의 모든 순간, 한 탭에서" };

/** What a page tells search engines: its representative address, or none, and whether to index it. */
export interface Indexing {
  /** Path and query of the representative address; null = state none. */
  canonical: string | null;
  index: boolean;
}

export const NOINDEX: Indexing = { canonical: null, index: false };

/** The final title: "{title} | 킥탭", or the title as given when `absolute`. */
export function fullTitle(title: string, absolute = false): string {
  return absolute ? title : `${title} | ${BRAND}`;
}

export function pageMetadata({
  title,
  description = DEFAULT_DESCRIPTION,
  indexing,
  absolute = false,
}: {
  title: string;
  description?: string;
  indexing: Indexing;
  absolute?: boolean;
}): Metadata {
  const shown = fullTitle(title, absolute);
  return {
    title: { absolute: shown },
    description,
    alternates: indexing.canonical === null ? undefined : { canonical: indexing.canonical },
    robots: indexing.index ? undefined : { index: false, follow: true },
    openGraph: {
      type: "website",
      siteName: SITE_NAME,
      locale: "ko_KR",
      title: shown,
      description,
      url: indexing.canonical ?? undefined,
      images: [SHARE_IMAGE],
    },
    twitter: { card: "summary_large_image", title: shown, description, images: [SHARE_IMAGE.url] },
  };
}
